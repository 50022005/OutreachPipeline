"""Independent, opt-in check execution from a committed clean checkout."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

from core.orchestrator.config import ROOT, PipelineError, private_file
from core.orchestrator.database import transaction
from core.orchestrator.security import redact
from core.orchestrator.workflow import _transition, audit, entity
from core.outreach.contracts import plain
from core.outreach.drafts import home_of
from core.solution.validation import digest
from core.solution.documents import md
from core.builds.contracts import CATEGORIES, PLAN, validate
from core.builds.repository import git, linked, process_env, safe_name, secret_check, tree, tree_hash
from core.builds.service import validate_build


def check_plan(plan, spec, home):
    validate(plan, PLAN)
    files = {}
    for item in plan["files"]:
        name = safe_name(item["path"])
        if name.casefold() in {n.casefold() for n in files}:
            raise PipelineError("Independent QA file paths must be unique")
        secret_check(item["content"])
        if len(item["content"].encode("utf-8")) > 100000:
            raise PipelineError("Independent QA file exceeds the 100 KB UTF-8 byte allowance")
        files[name] = item["content"]
    if sum(len(v.encode()) for v in files.values()) > 200000:
        raise PipelineError("Independent QA files exceed the staged context allowance")
    checks = plan["checks"]
    if len({c["id"] for c in checks}) != len(checks):
        raise PipelineError("QA check IDs must be unique")
    if {c["category"] for c in checks} != set(CATEGORIES) or checks[0]["category"] != "clean_install":
        raise PipelineError("QA requires clean install first and all unit/integration/e2e/edge/security/dependency/lint/type categories")
    criteria = {c["id"] for c in spec["acceptance_criteria"]}
    if {i for c in checks if c["category"] == "e2e" for i in c["criterion_ids"]} != criteria:
        raise PipelineError("Each acceptance criterion needs an independent end-to-end check")
    for check in checks:
        if check["category"] == "e2e" and not any(arg.startswith("{qa}/") for arg in check["argv"]):
            raise PipelineError("End-to-end checks must use a separately staged independent QA file")
        if set(check["criterion_ids"]) - criteria:
            raise PipelineError("QA plan references an unknown acceptance criterion")
        if check["argv"][0] not in {"{python}", "{node}", "{git}"}:
            raise PipelineError("QA executable must be an explicit python/node/git placeholder; no shell strings")
        for arg in check["argv"]:
            if arg.startswith("{qa}/") and safe_name(arg[5:]) not in files:
                raise PipelineError("QA command refers to a missing independently staged file")
            if ("\x00" in arg or re.search(r"\.env(?:$|[./\\'\"\s])", arg, re.I) or str(home).casefold() in arg.casefold()
                    or str(ROOT).casefold() in arg.casefold()):
                raise PipelineError("QA commands cannot request private state, engine files, or credentials")


def execute_check(check, root, scratch):
    executables = {"{python}": sys.executable, "{node}": shutil.which("node"), "{git}": shutil.which("git")}
    binary = executables[check["argv"][0]]
    result = {"id": check["id"], "category": check["category"], "criterion_ids": check["criterion_ids"],
              "argv": check["argv"], "exit_code": None, "status": "blocked", "output": ""}
    if not binary:
        result["output"] = "Requested executable is unavailable"
        return result
    env = process_env()
    # Auth, user profiles, .env, and private pipeline locations are never inherited.
    env.update(HOME=str(scratch), USERPROFILE=str(scratch), PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1",
               PIP_NO_INDEX="1", PIP_DISABLE_PIP_VERSION_CHECK="1", GIT_CONFIG_GLOBAL=os.devnull)
    output = scratch / (check["id"] + ".log")
    try:
        with output.open("xb") as stream:
            arguments = [str(scratch / "qa_suite" / arg[5:]) if arg.startswith("{qa}/") else arg for arg in check["argv"][1:]]
            process = subprocess.run([binary, *arguments], cwd=root, env=env, stdout=stream,
                                     stderr=subprocess.STDOUT, timeout=check["timeout_seconds"], shell=False)
        result.update(exit_code=process.returncode, status="passed" if process.returncode == 0 else "failed")
    except subprocess.TimeoutExpired:
        result["output"] = "Check timed out; execution is not a pass. "
        result["status"] = "failed"
    except OSError:
        result["output"] = "Check could not be launched. "
    if output.exists() and not linked(output):
        with output.open("rb") as stream:
            captured = stream.read(64001)
        result["output"] += redact(captured[:64000].decode("utf-8", errors="replace"))
        result["output_truncated"] = len(captured) > 64000
    return result


def report_files(build_id, number, result, plan):
    lines = [f"# QA round {number}: {build_id}", "", "PASS" if result["passed"] else "FAIL — repair or human escalation required", "",
             "Commit: " + result["commit"], "Tree: " + result["tree_hash"], "",
             "Fresh local clone; commands ran in separate processes with a restricted environment. This is not an OS security sandbox.", "",
             "## Acceptance criteria", "", "| Criterion | Check | Result |", "|---|---|---|"]
    for check in result["checks"]:
        for criterion in check["criterion_ids"] if check["category"] == "e2e" else []:
            lines.append(f"| {criterion} | {check['id']} | {check['status']} |")
    lines += ["", "## Check evidence and reproduction", ""]
    for check in result["checks"]:
        lines += [f"### {check['id']} ({check['category']}): {check['status']}", "",
                  "Argv: " + md(json.dumps(check["argv"])), f"Exit: {check['exit_code']}", "",
                  "Captured output (JSON and Markdown escaped): " + md(json.dumps(check["output"])), ""]
    lines += ["Coverage: inspect captured unit/integration output. No aggregate coverage percentage is inferred.", "",
              "Source unchanged during checks: " + str(result["source_unchanged"]), "",
              "## Manual product checklist", "", *["- [ ] " + md(text) for text in plan["manual_checklist"]], "",
              "Clean checkout for operator inspection: " + result["checkout"], ""]
    return {"report.md": "\n".join(lines), "results.json": json.dumps(result, indent=2) + "\n"}


def run(db, build_id, plan, *, allow_execution=False, note=None, reviewer=None, dry_run=False):
    row, metadata, root, spec = validate_build(db, build_id)
    check_plan(plan, spec, home_of(db))
    existing = db.execute("SELECT q.*,e.commit_hash,e.plan FROM qa_reports q JOIN qa_executions e ON e.report_id=q.id WHERE q.build_id=? ORDER BY q.round DESC LIMIT 1", (build_id,)).fetchone()
    encoded = json.dumps(plan, sort_keys=True)
    if existing and existing["commit_hash"] == metadata["commit_hash"] and existing["plan"] == encoded:
        validate_report(db, build_id, require_pass=False)
        return {"build_id": build_id, "report_id": existing["id"], "passed": bool(existing["passed"]), "unchanged": True, "dry_run": dry_run}
    if existing and existing["commit_hash"] == metadata["commit_hash"]:
        raise PipelineError("Preserve the executed QA plan; repair the failed build before another round")
    if entity(db, "lead", row["lead_id"])["status"] != "building":
        raise PipelineError("QA requires a committed build awaiting checks")
    number = row["attempts"] + 1
    if number > 3:
        raise PipelineError("Three QA rounds exhausted; human escalation required")
    if dry_run:
        return {"build_id": build_id, "round": number, "dry_run": True, "commands": len(plan["checks"]), "executed": False}
    if not allow_execution:
        raise PipelineError("QA executes project code; review the plan and pass --allow-execution with a human --note")
    plain(note, "Human reviewed-command execution note")
    with transaction(db):
        validate_build(db, build_id)
        if entity(db, "build", build_id)["attempts"] != number - 1:
            raise PipelineError("QA round changed concurrently; refresh the build")
        if db.execute("SELECT 1 FROM qa_jobs WHERE build_id=? AND round=?", (build_id, number)).fetchone():
            raise PipelineError("QA round already reserved or interrupted; human reconciliation is required")
        db.execute("INSERT INTO qa_jobs(build_id,round,commit_hash,plan_hash,status) VALUES(?,?,?,?,'started')", (build_id, number, metadata["commit_hash"], digest(plan)))
        audit(db, "qa_checks_started", build_id, {"round": number, "commit": metadata["commit_hash"], "plan_hash": digest(plan), "human_note": note})
    scratch = Path(tempfile.mkdtemp(prefix="pipeline-qa-"))
    for item in plan["files"]:
        path = scratch / "qa_suite" / item["path"]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(item["content"], encoding="utf-8", newline="\n")
    checkout = scratch / "checkout"
    git(scratch, "clone", "--quiet", "--no-hardlinks", "--no-checkout", "--", str(root), str(checkout))
    git(checkout, "checkout", "--quiet", "--detach", metadata["commit_hash"])
    before = tree(checkout)
    if tree_hash(checkout) != metadata["tree_hash"]:
        raise PipelineError("Clean checkout does not match the recorded build tree")
    checks = [execute_check(check, checkout, scratch) for check in plan["checks"]]
    unchanged = all((checkout / name).is_file() and not any(linked(p) for p in [(checkout / name), *(checkout / name).parents] if p == checkout or p.is_relative_to(checkout))
                    and hashlib.sha256((checkout / name).read_bytes()).hexdigest() == sha for name, sha in before.items())
    qa_unchanged = all((scratch / "qa_suite" / item["path"]).is_file()
                       and not any(linked(p) for p in [(scratch / "qa_suite" / item["path"]), *(scratch / "qa_suite" / item["path"]).parents] if p == scratch or p.is_relative_to(scratch))
                       and (scratch / "qa_suite" / item["path"]).read_bytes() == item["content"].encode()
                       for item in plan["files"])
    result = {"commit": metadata["commit_hash"], "tree_hash": metadata["tree_hash"], "checks": checks,
              "qa_plan": plan,
              "source_unchanged": unchanged, "qa_suite_unchanged": qa_unchanged, "checkout": str(checkout), "passed": unchanged and qa_unchanged and all(c["status"] == "passed" for c in checks),
              "reviewer_run_id": None, "independence": "Clean committed checkout and separate command processes; no Builder claims used as test results"}
    if reviewer:
        try:
            verdict, run_id = reviewer(db, row, metadata, spec, result)
            result["reviewer_run_id"] = run_id
            result["model_review"] = verdict
            result["passed"] = result["passed"] and verdict["passed"] and all(c["passed"] for c in verdict["criteria"]) and not verdict["failures"]
        except PipelineError:
            result["passed"] = False
            result["model_review_error"] = "Independent reviewer unavailable or invalid; inspect audited runner records"
    files = report_files(build_id, number, result, plan)
    report_id = f"qa-{build_id}-{number}"
    folder = private_file(home_of(db), f"leads/{row['lead_id']}/qa/round_{number}")
    with transaction(db):
        validate_build(db, build_id)
        if entity(db, "build", build_id)["attempts"] != number - 1:
            raise PipelineError("QA round changed concurrently; preserve output for human review")
        folder.mkdir(parents=True, exist_ok=False)
        for name, content in files.items():
            (folder / name).write_text(content, encoding="utf-8", newline="\n")
        relative = str((folder / "report.md").relative_to(home_of(db)))
        db.execute("INSERT INTO qa_reports VALUES(?,?,?,?,?)", (report_id, build_id, number, int(result["passed"]), relative))
        db.execute("INSERT INTO qa_executions(report_id,commit_hash,tree_hash,plan,results,files,reviewer_run_id) VALUES(?,?,?,?,?,?,?)", (report_id, metadata["commit_hash"], metadata["tree_hash"], encoded, json.dumps(result, sort_keys=True), json.dumps(files), result["reviewer_run_id"]))
        db.execute("UPDATE builds SET attempts=?,status=? WHERE id=?", (number, "qa_passed" if result["passed"] else "qa_failed", build_id))
        db.execute("UPDATE qa_jobs SET status='completed' WHERE build_id=? AND round=?", (build_id, number))
        _transition(db, row["lead_id"], "qa_passed" if result["passed"] else "qa_failed")
        audit(db, "independent_qa_executed", build_id, {"round": number, "passed": result["passed"], "plan_hash": digest(plan), "human_note": note})
        if not result["passed"] and number == 3:
            audit(db, "qa_rounds_exhausted", build_id, {"summary": "Three failed QA rounds; stop for human escalation"})
    return {"build_id": build_id, "report_id": report_id, "round": number, "passed": result["passed"], "path": str(folder / "report.md"), "checkout": str(checkout), "escalated": number == 3 and not result["passed"]}


def validate_report(db, build_id, *, require_pass=True):
    row, metadata, root, spec = validate_build(db, build_id)
    record = db.execute("SELECT q.*,e.commit_hash,e.tree_hash,e.plan,e.results,e.files FROM qa_reports q JOIN qa_executions e ON e.report_id=q.id WHERE q.build_id=? ORDER BY q.round DESC LIMIT 1", (build_id,)).fetchone()
    if not record or record["commit_hash"] != metadata["commit_hash"] or record["tree_hash"] != metadata["tree_hash"]:
        raise PipelineError("Current commit needs an independently executed QA report")
    result = json.loads(record["results"])
    if require_pass and (not record["passed"] or not result["passed"]):
        raise PipelineError("Latest independent QA report has not passed")
    folder = private_file(home_of(db), record["report_path"]).parent
    expected = json.loads(record["files"])
    if linked(folder) or {p.name for p in folder.iterdir()} != set(expected) or any(linked(folder / n) or (folder / n).read_text(encoding="utf-8") != text for n, text in expected.items()):
        raise PipelineError("QA report artifacts were changed or are missing")
    return record
