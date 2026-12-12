"""CLI orchestration; deterministic paths do not spend model tokens."""
import json
import sqlite3
from pathlib import Path
import uuid

from core.orchestrator.config import ROOT, PipelineError
from core.research.contracts import ASSESSMENT, SCOUT_OUTPUT
from core.research.leads import qualify, scout, source_map
from core.research.pages import PublicFetcher
from core.router.dispatch import dispatch
from core.runners.adapters import CLIAdapter


def preview(db, bundle, assessments, settings, offers, *, fetch=False):
    # Copy current suppression, duplicates, and daily counts into an ephemeral DB.
    # Run the real ingestion/qualification logic against that copy, not a mock.
    memory = sqlite3.connect(":memory:")
    memory.row_factory = sqlite3.Row
    try:
        db.backup(memory)
        memory.execute("PRAGMA foreign_keys=ON")
        intake = scout(memory, bundle, settings, fetcher=PublicFetcher() if fetch else None)
        decisions = []
        for result in intake["results"]:
            if result["result"] == "new":
                decisions.extend(qualify(memory, assessments, settings, offers, lead_id=result["id"], dry_run=True)["results"])
        return {"dry_run": True, "scout": intake["results"], "qualification": decisions,
                "persistent_writes": False, "model_calls": 0}
    finally:
        memory.close()


def run_qualifier(db, paths, ident, models, budgets, *, allow_external=False):
    if not allow_external:
        raise PipelineError("Runner qualification requires --allow-external and approved model/budget configuration")
    lead = db.execute("SELECT * FROM leads WHERE id=?", (ident,)).fetchone()
    if not lead or lead["status"] not in {"new", "researched"}:
        raise PipelineError("Select an existing lead still in research")
    if not models.get("verified_at"):
        raise PipelineError("Verify model mappings before qualification")
    # Only this lead's captured pages are staged, with no credentials or other leads.
    sources = source_map(db, ident)
    payload = json.dumps({"lead": dict(lead), "sources": sources})
    if len(payload.encode()) > 60000:
        raise PipelineError("Research exceeds runner context allowance; supply a reviewed compact assessment instead")
    # Dispatch checks activation and the approved per-agent budget before launching.
    # Do not create staging files if the agent remains proposed.
    from core.orchestrator.config import load_yaml
    registry = load_yaml(ROOT / "registry.yaml")
    agent = next(a for a in registry["agents"] if a["name"] == "qualifier")
    if agent["status"] != "active":
        raise PipelineError("Qualifier remains proposed; a human must approve activation and its budget first")
    stage = paths.home / "inputs" / ("qualifier-" + uuid.uuid4().hex)
    stage.mkdir(parents=True)
    input_path = stage / "task.json"
    input_path.write_text(payload, encoding="utf-8")
    result = dispatch(db, agent="qualifier", project=ident,
        spec=(ROOT / "agents/qualifier/AGENT.md").read_text(encoding="utf-8") +
             "\nUse the supplied ASSESSMENT schema as the exact output contract. Never infer absent contact, size, country, or problem evidence.",
        schema=ASSESSMENT, input_paths=[input_path], input_root=stage, tier=agent["tier"],
        models=models.get("tiers", {}), runners=[CLIAdapter(n, s) for n, s in models.get("runners", {}).items()],
        limits=budgets["tokens"], token_limit=agent["budget_tokens"], runs_root=paths.home / "runs",
        capabilities=["structured_output"], allow_external=True)
    return json.loads(Path(result["output_path"]).read_text(encoding="utf-8"))


def run_scout(db, paths, query, settings, models, budgets, *, allow_external=False):
    if not allow_external:
        raise PipelineError("Search-runner dispatch requires --allow-external")
    from core.orchestrator.config import load_yaml
    registry = load_yaml(ROOT / "registry.yaml")
    agent = next(a for a in registry["agents"] if a["name"] == "scout")
    if agent["status"] != "active":
        raise PipelineError("Scout remains proposed; a human must approve activation, web capability, and budget first")
    if not models.get("verified_at"):
        raise PipelineError("Verify model mappings before discovery")
    if not isinstance(query, str) or not 1 <= len(query.strip()) <= 1000:
        raise PipelineError("Search query must contain 1–1000 characters")
    stage = paths.home / "inputs" / ("scout-" + uuid.uuid4().hex)
    stage.mkdir(parents=True)
    input_path = stage / "task.json"
    input_path.write_text(json.dumps({"query": query, "target_countries": settings["target_countries"],
        "company_size": settings["company_size"], "niche": settings.get("niche"), "maximum_candidates": 50}), encoding="utf-8")
    result = dispatch(db, agent="scout", project="stella-outreach-discovery",
        spec=(ROOT / "agents/scout/AGENT.md").read_text(encoding="utf-8") +
             "\nUse public company pages only. Return exact signal quotes and source URLs; no invented size/country/contact. The engine independently re-fetches and checks signal quotes.",
        schema=SCOUT_OUTPUT, input_paths=[input_path], input_root=stage, tier=agent["tier"],
        models=models.get("tiers", {}), runners=[CLIAdapter(n, s) for n, s in models.get("runners", {}).items()],
        limits=budgets["tokens"], token_limit=agent["budget_tokens"], runs_root=paths.home / "runs",
        capabilities=["structured_output", "web_research"], allow_external=True)
    data = json.loads(Path(result["output_path"]).read_text(encoding="utf-8"))
    if not data["candidates"]:
        return None
    return {"candidates": data["candidates"], "sources": []}
