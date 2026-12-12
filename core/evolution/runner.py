import json
from pathlib import Path
import uuid

from core.orchestrator.config import ROOT, PipelineError, load_yaml
from core.router.dispatch import dispatch
from core.runners.adapters import CLIAdapter
from core.evolution.contracts import FORGE, IMPROVEMENT, RETROSPECTIVE
from core.evolution.evidence import collect


def run(db, paths, agent, task, models, budgets, *, allow_external=False):
    if not allow_external:
        raise PipelineError("Evolution model execution requires --allow-external")
    entry = next(a for a in load_yaml(ROOT / "registry.yaml")["agents"] if a["name"] == agent)
    if entry["status"] != "active":
        raise PipelineError(f"{agent} remains proposed; human activation and budget are required")
    if not models.get("verified_at"):
        raise PipelineError("Verify model mappings before evolution model execution")
    schema = {"retrospective": RETROSPECTIVE, "improver": IMPROVEMENT, "forge": FORGE}[agent]
    if agent == "retrospective":
        task = {"evidence": collect(db, task.get("limit", 30))}
    # Improver/Forge get only explicitly selected compact task data, never lead folders.
    data = json.dumps(task)
    if len(data.encode()) > 60000:
        raise PipelineError("Evolution context exceeds the staged allowance")
    folder = paths.home / "inputs" / (agent + "-" + uuid.uuid4().hex)
    folder.mkdir(parents=True)
    file = folder / "task.json"
    file.write_text(data, encoding="utf-8")
    result = dispatch(db, agent=agent, project="evolution", spec=(ROOT / f"agents/{agent}/AGENT.md").read_text(encoding="utf-8"),
        schema=schema, input_paths=[file], input_root=folder, tier=entry["tier"], models=models.get("tiers", {}),
        runners=[CLIAdapter(n, s) for n, s in models.get("runners", {}).items()], limits=budgets["tokens"],
        token_limit=entry["budget_tokens"], runs_root=paths.home / "runs", capabilities=["structured_output"], allow_external=True)
    return json.loads(Path(result["output_path"]).read_text(encoding="utf-8"))
