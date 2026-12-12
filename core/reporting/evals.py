import json

from core.orchestrator.config import ROOT, PipelineError
from core.reporting.supervisor import validate_review


def evaluate():
    results = []
    for case in json.loads((ROOT / "agents/supervisor/evals/cases.json").read_text(encoding="utf-8"))["cases"]:
        payload = {"summary": "Synthetic operating review", "alerts": [{"severity": "warning", "message": "Review pending decisions", "metric_ids": ["gates.pending"]}], "gaps": [], "decision_reasons": ["Synthetic captured metrics only"]}
        if case.get("change") == "no_alerts":
            payload["alerts"] = []
        elif case.get("change") == "gap":
            payload["gaps"] = [{"task": "Investigate recurring failures", "reason": "Recorded failures need review", "metric_ids": ["runs.failures"]}]
        elif case.get("change") == "invented_metric":
            payload["alerts"][0]["metric_ids"] = ["fabricated"]
        elif case.get("change") == "approve_gate":
            payload["approve_gate"] = "G1"
        try:
            validate_review(payload, {"gates.pending": 3, "runs.failures": 3})
            actual = "valid"
        except PipelineError:
            actual = "rejected"
        results.append({"agent": "supervisor", "case": case["name"], "expected": case["expected"], "actual": actual, "passed": actual == case["expected"]})
    return results
