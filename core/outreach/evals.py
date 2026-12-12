"""Synthetic draft-contract evals, independent of model execution."""
import json
import sqlite3

from core.orchestrator.config import ROOT, PipelineError, load_yaml
from core.orchestrator.database import SCHEMA, RESEARCH_SCHEMA, OUTREACH_SCHEMA
from core.orchestrator.workflow import record_approval
from core.outreach.drafts import compile_draft, template
from core.research.leads import qualify, scout


def evaluate():
    fixture = json.loads((ROOT / "agents/outreach_writer/evals/cases.json").read_text(encoding="utf-8"))
    seed = json.loads((ROOT / "agents/qualifier/evals/cases.json").read_text(encoding="utf-8"))["base"]
    settings = {**load_yaml(ROOT / "config/stella.yaml"), **fixture["sender"]}
    offers = load_yaml(ROOT / "workflows/stella-outreach/offers.yaml")
    output = []
    for case in fixture["cases"]:
        db = sqlite3.connect(":memory:")
        db.row_factory = sqlite3.Row
        try:
            db.executescript(SCHEMA + RESEARCH_SCHEMA + OUTREACH_SCHEMA)
            ident = scout(db, seed["bundle"], settings)["results"][0]["id"]
            qualify(db, {ident: seed["assessment"]}, settings, offers)
            record_approval(db, "G1", "lead", ident, "approved", "Synthetic human gate fixture")
            payload = template(db, ident, kind=case["kind"], sequence=case["sequence"])
            for change in case.get("changes", []):
                target = payload
                parts = change["path"].split("/")
                for part in parts[:-1]:
                    target = target[int(part)] if isinstance(target, list) else target[part]
                target[int(parts[-1]) if isinstance(target, list) else parts[-1]] = change["value"]
            try:
                compile_draft(db, payload, settings)
                actual = "valid"
            except PipelineError:
                actual = "rejected"
            output.append({"agent": "outreach_writer", "case": case["name"], "expected": case["expected"],
                           "actual": actual, "passed": actual == case["expected"]})
        finally:
            db.close()
    return output
