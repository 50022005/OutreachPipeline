import hashlib
import json
from pathlib import Path

from core.orchestrator.config import PipelineError
from core.orchestrator.database import transaction
from core.orchestrator.workflow import (_transition, approval_fingerprint, audit, entity, is_suppressed,
                                        latest_spec)
from core.outreach.contracts import plain
from core.solution.handoff import validate_acceptance
from core.solution.service import validate_current
from core.builds.contracts import BUILD, validate
from core.builds.repository import git, repository_path, safe_name, secret_check, tree, tree_hash


def latest(db, lead_id):
    row = db.execute("SELECT b.* FROM builds b JOIN build_documents d ON d.build_id=b.id WHERE b.lead_id=? ORDER BY b.rowid DESC LIMIT 1", (lead_id,)).fetchone()
    if not row:
        raise PipelineError("No managed build exists for this lead")
    return row


def accepted_spec(db, lead_id):
    lead = entity(db, "lead", lead_id)
    if is_suppressed(db, lead):
        raise PipelineError("Suppressed leads cannot build or deliver")
    spec = latest_spec(db, lead_id)
    _, payload, _ = validate_current(db, spec["id"], ready=True)
    acceptance = validate_acceptance(db, spec["id"])
    return lead, spec, payload, acceptance


def check_payload(payload, spec):
    validate(payload, BUILD)
    if payload["lead_id"] != spec["lead_id"]:
        raise PipelineError("Builder output targets another lead")
    files = {}
    for item in payload["files"]:
        name = safe_name(item["path"])
        if name.split("/")[0].casefold() == "qa_suite":
            raise PipelineError("Builder cannot supply the independent QA suite")
        if name.casefold() in {"approved_spec.json", "acceptance_criteria.md", "change_requests.md"}:
            raise PipelineError("Builder cannot overwrite engine handoff or change-request records")
        if name.casefold() in {n.casefold() for n in files}:
            raise PipelineError("Project paths must be unique, including case")
        secret_check(item["content"])
        if len(item["content"].encode("utf-8")) > 100000:
            raise PipelineError("Project file exceeds the 100 KB UTF-8 byte allowance")
        files[name] = item["content"]
    if "README.md" not in files or ".env.example" not in files:
        raise PipelineError("Builder output requires README.md and .env.example placeholders")
    if sum(len(v.encode()) for v in files.values()) > 500000:
        raise PipelineError("Builder file manifest exceeds its context allowance")
    ids = [m["id"] for m in payload["milestones"]]
    if len(set(ids)) != len(ids) or set(ids) != {m["id"] for m in spec["milestones"]}:
        raise PipelineError("Builder commits must cover exactly the approved milestone IDs")
    assigned = [p for m in payload["milestones"] for p in m["paths"]]
    if len(assigned) != len(set(assigned)) or set(assigned) != set(files):
        raise PipelineError("Each generated file must belong to exactly one milestone commit")
    criteria = {c["id"] for c in spec["acceptance_criteria"]}
    if {t["criterion_id"] for t in payload["tests"]} != criteria or any(t["path"] not in files for t in payload["tests"]):
        raise PipelineError("Every acceptance criterion needs a supplied test file")
    for text in payload["change_requests"]:
        secret_check(text)
    files["change_requests.md"] = "# Change requests\n\n" + ("\n".join("- " + text.replace("\n", " ") for text in payload["change_requests"]) or "None proposed.") + "\n"
    files["APPROVED_SPEC.json"] = json.dumps(spec, indent=2) + "\n"
    files["ACCEPTANCE_CRITERIA.md"] = "# Acceptance criteria\n\n" + "\n".join(
        f"- {c['id']} ({c['scope_id']}): Given {c['given']}, when {c['when']}, then {c['then']}." for c in spec["acceptance_criteria"]) + "\n"
    return files


def validate_build(db, build_id):
    row = entity(db, "build", build_id)
    metadata = db.execute("SELECT * FROM build_documents WHERE build_id=?", (build_id,)).fetchone()
    if not metadata:
        raise PipelineError("Build has no managed provenance")
    lead, spec, payload, acceptance = accepted_spec(db, row["lead_id"])
    if spec["id"] != row["spec_id"] or metadata["spec_fingerprint"] != approval_fingerprint(db, "spec", spec):
        raise PipelineError("Build no longer matches the current accepted specification")
    if acceptance["id"] != metadata["acceptance_id"]:
        raise PipelineError("Client acceptance changed; existing build requires human reconciliation")
    root = repository_path(metadata["workspace"], Path(row["repo_path"]).name)
    if root.resolve() != Path(row["repo_path"]).resolve() or not root.is_dir():
        raise PipelineError("Build repository is missing or outside its recorded workspace")
    if not (root / ".git").is_dir() or (root / ".git").is_symlink():
        raise PipelineError("Build must be a standalone Git repository")
    if tree_hash(root) != metadata["tree_hash"] or git(root, "rev-parse", "HEAD") != metadata["commit_hash"] or git(root, "status", "--porcelain", "--untracked-files=all"):
        raise PipelineError("Build code/commit changed after its recorded handoff")
    return row, metadata, root, payload


def build(db, paths, lead_id, payload=None, *, reason=None, provenance=None, dry_run=False):
    lead, spec, scoped, acceptance = accepted_spec(db, lead_id)
    if lead["status"] not in {"client_accepted", "building", "qa_failed", "qa_passed"}:
        raise PipelineError("Build requires the accepted or build/QA stage")
    existing = db.execute("SELECT b.* FROM builds b JOIN build_documents d ON d.build_id=b.id WHERE b.lead_id=? ORDER BY b.rowid DESC LIMIT 1", (lead_id,)).fetchone()
    if payload is None:
        if existing:
            validate_build(db, existing["id"])
            return {"build_id": existing["id"], "repo_path": existing["repo_path"], "unchanged": True, "dry_run": dry_run}
        return {"lead_id": lead_id, "spec_id": spec["id"], "ready_for_builder": True, "build_started": False, "dry_run": dry_run}
    validate(payload, BUILD)
    if payload["spec_id"] != spec["id"]:
        raise PipelineError("Builder output does not match the accepted spec version")
    files = check_payload(payload, scoped)
    encoded = json.dumps(payload, sort_keys=True)
    if existing:
        _, previous, root, _ = validate_build(db, existing["id"])
        if Path(previous["workspace"]).resolve() != paths.workspace:
            raise PipelineError("Use the build's originally recorded workspace")
        if previous["payload"] == encoded:
            return {"build_id": existing["id"], "repo_path": str(root), "unchanged": True, "dry_run": dry_run}
        if lead["status"] != "qa_failed":
            raise PipelineError("Code changes require a failed QA round and a human repair reason")
        if existing["attempts"] >= 3:
            raise PipelineError("Three QA rounds exhausted; human escalation required")
        plain(reason, "Human repair reason")
        build_id = existing["id"]
    else:
        if lead["status"] not in {"client_accepted", "building"}:
            raise PipelineError("A new build must start before QA")
        build_id = "build-" + hashlib.sha256((lead_id + spec["id"]).encode()).hexdigest()[:24]
        root = repository_path(paths.workspace, build_id)
        if root.exists():
            raise PipelineError("Project path already exists; preserve it for operator inspection")
    if dry_run:
        return {"build_id": build_id, "repo_path": str(root), "files": sorted(files), "dry_run": True, "writes": False}
    # Model provenance is supplied only by the runner wrapper, never from model JSON.
    provenance = provenance or {"runner": "manual", "model": "human", "run_id": None}
    if provenance["run_id"]:
        actual = db.execute("SELECT * FROM agent_runs WHERE id=? AND agent='builder' AND project=? AND outcome='completed'", (provenance["run_id"], lead_id)).fetchone()
        if not actual or actual["runner"] != provenance["runner"] or actual["model"] != provenance["model"]:
            raise PipelineError("Builder provenance does not match a completed audited run")
    elif provenance not in ({"runner": "manual", "model": "human", "run_id": None}, {"runner": "current_chat", "model": "unreported", "run_id": None}):
        raise PipelineError("Manual imports cannot claim model runner provenance")
    with transaction(db):
        # Recheck the accepted contract inside the state mutation transaction.
        accepted_spec(db, lead_id)
        if not existing:
            root.mkdir(parents=True)
            git(root, "init", "--quiet", "--initial-branch=codex/build")
        else:
            for old in tree(root):
                if old not in files:
                    (root / old).unlink()
            git(root, "add", "-A")
        for item in payload["milestones"]:
            names = list(item["paths"])
            if item is payload["milestones"][0]:
                names += ["change_requests.md", "APPROVED_SPEC.json", "ACCEPTANCE_CRITERIA.md"]
            for name in names:
                target = root / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(files[name], encoding="utf-8", newline="\n")
            git(root, "add", "--", *names)
            git(root, "commit", "--quiet", "--allow-empty", "-m", f"{item['id']}: {item['message'][:160]}")
        snapshot, commit = tree_hash(root), git(root, "rev-parse", "HEAD")
        if not existing:
            db.execute("INSERT INTO builds(id,lead_id,spec_id,repo_path,status) VALUES(?,?,?,?,'building')", (build_id, lead_id, spec["id"], str(root)))
            db.execute("INSERT INTO build_documents VALUES(?,?,?,?,?,?,?,?,?,?)", (build_id, str(paths.workspace), approval_fingerprint(db, "spec", spec), acceptance["id"], encoded, commit, snapshot, provenance["runner"], provenance["model"], provenance["run_id"]))
        else:
            db.execute("UPDATE builds SET status='building',revision=revision+1 WHERE id=?", (build_id,))
            db.execute("UPDATE build_documents SET payload=?,commit_hash=?,tree_hash=?,builder_runner=?,builder_model=?,builder_run_id=? WHERE build_id=?", (encoded, commit, snapshot, provenance["runner"], provenance["model"], provenance["run_id"], build_id))
        db.execute("INSERT INTO build_revisions(build_id,commit_hash,tree_hash,payload,reason) VALUES(?,?,?,?,?)", (build_id, commit, snapshot, encoded, reason or "Initial accepted-spec build"))
        if lead["status"] != "building":
            _transition(db, lead_id, "building")
        audit(db, "build_committed", build_id, {"commit": commit, "tree_hash": snapshot, "runner": provenance["runner"], "model": provenance["model"], "run_id": provenance["run_id"]})
    return {"build_id": build_id, "repo_path": str(root), "commit": commit, "tree_hash": snapshot, "build_started": True}


def review(db, build_id):
    row, metadata, root, _ = validate_build(db, build_id)
    return {"build": dict(row), "commit": metadata["commit_hash"], "tree_hash": metadata["tree_hash"],
            "builder": {"runner": metadata["builder_runner"], "model": metadata["builder_model"]},
            "qa": [dict(r) for r in db.execute("SELECT * FROM qa_reports WHERE build_id=? ORDER BY round", (build_id,))]}
