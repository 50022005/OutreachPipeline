import json
from pathlib import Path
import uuid

from core.orchestrator.config import ROOT, PipelineError, load_yaml
from core.router.dispatch import dispatch
from core.runners.adapters import CLIAdapter
from core.builds.contracts import BUILD, QA_REVIEW
from core.builds.repository import tree
from core.builds.service import accepted_spec, validate_build


def available(agent, models):
    entry = next(a for a in load_yaml(ROOT / "registry.yaml")["agents"] if a["name"] == agent)
    if entry["status"] != "active":
        raise PipelineError(f"{agent} remains proposed; human activation and budget are required")
    if not models.get("verified_at"):
        raise PipelineError("Verify model mappings before Builder/QA execution")
    return entry


def invoke(db, paths, lead_id, agent, payload, schema, models, budgets, *, exclude_runner=None, exclude_model=None):
    entry = available(agent, models)
    task = json.dumps(payload)
    if len(task.encode()) > 60000:
        raise PipelineError("Build/QA task exceeds staged context allowance; provide a reviewed compact project")
    folder = paths.home / "inputs" / (agent + "-" + uuid.uuid4().hex)
    folder.mkdir(parents=True)
    path = folder / "task.json"
    path.write_text(task, encoding="utf-8")
    result = dispatch(db, agent=agent, project=lead_id,
        spec=(ROOT / f"agents/{agent}/AGENT.md").read_text(encoding="utf-8"), schema=schema,
        input_paths=[path], input_root=folder, tier=entry["tier"], models=models.get("tiers", {}),
        runners=[CLIAdapter(n, s) for n, s in models.get("runners", {}).items()], limits=budgets["tokens"],
        token_limit=entry["budget_tokens"], runs_root=paths.home / "runs", capabilities=["structured_output"],
        exclude_runner=exclude_runner, exclude_model=exclude_model, allow_external=True)
    actual = db.execute("SELECT * FROM agent_runs WHERE id=?", (result["run_id"],)).fetchone()
    return json.loads(Path(result["output_path"]).read_text(encoding="utf-8")), {"runner": actual["runner"], "model": actual["model"], "run_id": result["run_id"]}


def builder(db, paths, lead_id, models, budgets, *, allow_external=False):
    if not allow_external:
        raise PipelineError("Builder runner requires --allow-external")
    available("builder", models)
    lead, spec, payload, _ = accepted_spec(db, lead_id)
    if lead["status"] not in {"client_accepted", "qa_failed"}:
        raise PipelineError("Builder model needs an accepted lead or failed-QA repair stage")
    prior = db.execute("SELECT attempts FROM builds WHERE lead_id=? ORDER BY rowid DESC LIMIT 1", (lead_id,)).fetchone()
    if prior and prior["attempts"] >= 3:
        raise PipelineError("Three QA rounds exhausted; no further Builder invocation is allowed")
    data = {"lead_id": lead_id, "spec_id": spec["id"], "accepted_spec": payload,
            "instructions": "Return a complete text file manifest, one file assignment per approved milestone, tests per criterion, README and .env.example placeholders. No tools, live credentials, execution, deployment, or scope expansion."}
    previous = db.execute("SELECT id FROM builds WHERE lead_id=? ORDER BY rowid DESC LIMIT 1", (lead_id,)).fetchone()
    if previous:
        _, _, root, _ = validate_build(db, previous["id"])
        data["current_files"] = {n: (root / n).read_text(encoding="utf-8") for n in tree(root)}
        report = db.execute("SELECT e.results FROM qa_executions e JOIN qa_reports q ON e.report_id=q.id WHERE q.build_id=? ORDER BY q.round DESC LIMIT 1", (previous["id"],)).fetchone()
        data["failed_qa"] = json.loads(report["results"]) if report else None
    return invoke(db, paths, lead_id, "builder", data, BUILD, models, budgets)


def reviewer(paths, models, budgets):
    available("qa", models)
    def review(db, row, metadata, spec, observations):
        if metadata["builder_runner"] == "current_chat" and metadata["builder_model"] == "unreported":
            raise PipelineError("Hosted Builder model identity is unreported; different-model independence cannot be attested. Deterministic QA remains available with its stated limits")
        _, _, root, _ = validate_build(db, row["id"])
        payload = {"accepted_spec": spec, "files": {n: (root / n).read_text(encoding="utf-8") for n in tree(root)},
                   "engine_observations": observations,
                   "instructions": "Independently inspect source and actual check evidence, including scope fit, tests, validation/auth, dependency evidence, edge cases, and README setup. Never trust Builder claims or invent missing executions; fail unresolved checks."}
        verdict, provenance = invoke(db, paths, row["lead_id"], "qa", payload, QA_REVIEW, models, budgets,
                                     exclude_runner=metadata["builder_runner"], exclude_model=metadata["builder_model"])
        expected = {c["id"] for c in spec["acceptance_criteria"]}
        ids = [c["criterion_id"] for c in verdict["criteria"]]
        if set(ids) != expected or len(ids) != len(set(ids)):
            raise PipelineError("Independent QA reviewer must assess every criterion exactly once")
        return verdict, provenance["run_id"]
    return review
