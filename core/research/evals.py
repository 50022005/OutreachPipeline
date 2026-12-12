"""Deterministic contract evals. These are not LLM quality measurements."""
from copy import deepcopy
import json
import sqlite3

from core.orchestrator.config import ROOT, load_yaml
from core.orchestrator.database import SCHEMA, RESEARCH_SCHEMA
from core.orchestrator.workflow import suppress
from core.research.leads import qualify, scout


def evaluate():
    settings = load_yaml(ROOT / "config/stella.yaml")
    offers = load_yaml(ROOT / "workflows/stella-outreach/offers.yaml")
    results = []
    for agent in ("scout", "qualifier"):
        fixture = json.loads((ROOT / "agents" / agent / "evals/cases.json").read_text(encoding="utf-8"))
        for case in fixture["cases"]:
            db = sqlite3.connect(":memory:")
            db.row_factory = sqlite3.Row
            try:
                db.executescript(SCHEMA + RESEARCH_SCHEMA)
                data = deepcopy(fixture["base"])
                for change in case.get("changes", []):
                    target = data
                    parts = change["path"].split("/")
                    for part in parts[:-1]:
                        target = target[int(part)] if isinstance(target, list) else target[part]
                    target[int(parts[-1]) if isinstance(target, list) else parts[-1]] = change["value"]
                if case.get("suppress"):
                    suppress(db, case["suppress"], "Synthetic eval suppression")
                intake = scout(db, data["bundle"], settings)
                if case.get("duplicate"):
                    intake = scout(db, data["bundle"], settings)
                if agent == "qualifier":
                    ident = intake["results"][0]["id"]
                    actual = qualify(db, {ident: data["assessment"]}, settings, offers)["results"][0]["decision"]
                else:
                    actual = intake["results"][0]["result"]
                results.append({"agent": agent, "case": case["name"], "expected": case["expected"],
                                "actual": actual, "passed": actual == case["expected"]})
            finally:
                db.close()
    return {"mode": "deterministic_stage_contracts", "model_calls": 0, "cases": results,
            "passed": sum(r["passed"] for r in results), "total": len(results)}
