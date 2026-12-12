import json
from pathlib import Path
import uuid

from core.orchestrator.config import ROOT, PipelineError, load_yaml
from core.orchestrator.workflow import entity, require_approval
from core.outreach.contracts import DRAFT, identity, policy
from core.outreach.drafts import title
from core.router.dispatch import dispatch
from core.runners.adapters import CLIAdapter


def run_writer(db, paths, lead_id, settings, models, budgets, *, allow_external=False):
    if not allow_external:
        raise PipelineError("Writer execution requires --allow-external")
    identity(settings)
    policy(settings)
    lead = entity(db, "lead", lead_id)
    require_approval(db, "G1", "lead", lead_id)
    registry = load_yaml(ROOT / "registry.yaml")
    agent = next(a for a in registry["agents"] if a["name"] == "outreach_writer")
    if agent["status"] != "active":
        raise PipelineError("Outreach Writer remains proposed; a human must approve activation and budget first")
    if not models.get("verified_at"):
        raise PipelineError("Verify model mappings before writing")
    context = {"lead": dict(lead), "subject": title(lead),
               "matches": [dict(r) for r in db.execute("SELECT * FROM matches WHERE lead_id=?", (lead_id,))],
               "evidence": [dict(r) for r in db.execute("SELECT * FROM evidence WHERE lead_id=?", (lead_id,))],
               "offers": load_yaml(ROOT / "workflows/stella-outreach/offers.yaml")["offers"]}
    payload = json.dumps(context)
    if len(payload.encode()) > 60000:
        raise PipelineError("Writer input exceeds context allowance; supply a compact reviewed draft")
    folder = paths.home / "inputs" / ("writer-" + uuid.uuid4().hex)
    folder.mkdir(parents=True)
    task = folder / "task.json"
    task.write_text(payload, encoding="utf-8")
    result = dispatch(db, agent="outreach_writer", project=lead_id,
        spec=(ROOT / "agents/outreach_writer/AGENT.md").read_text(encoding="utf-8") +
             '\nReturn an initial DRAFT contract, sequence zero. Use the supplied subject. Observation text must be exactly I noticed this on your site: "<excerpt>". The engine appends the sender/footer; do not include it in units.',
        schema=DRAFT, input_paths=[task], input_root=folder, tier=agent["tier"], models=models.get("tiers", {}),
        runners=[CLIAdapter(n, s) for n, s in models.get("runners", {}).items()], limits=budgets["tokens"],
        token_limit=agent["budget_tokens"], runs_root=paths.home / "runs", capabilities=["structured_output"], allow_external=True)
    draft = json.loads(Path(result["output_path"]).read_text(encoding="utf-8"))
    if draft["lead_id"] != lead_id or draft["kind"] != "initial" or draft["sequence"] != 0:
        raise PipelineError("Writer output targets a different lead or stage")
    return draft
