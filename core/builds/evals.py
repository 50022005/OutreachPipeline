"""Offline Builder/QA contract evals; no code, models, or shell commands run."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile

from core.orchestrator.config import ROOT, PipelineError
from core.builds.qa import check_plan
from core.builds.service import check_payload
from core.builds.synthetic import manifest, plan


def evaluate():
    spec = {"lead_id": "synthetic", "milestones": [{"id": "M1"}, {"id": "M2"}],
            "acceptance_criteria": [{"id": "AC1", "scope_id": "S1", "given": "East rows 10 and 20", "when": "CSV summary runs", "then": "East total is 30"}]}
    results = []
    for agent in ("builder", "qa"):
        cases = json.loads((ROOT / f"agents/{agent}/evals/cases.json").read_text(encoding="utf-8"))["cases"]
        for case in cases:
            payload = manifest("synthetic", "spec-synthetic") if agent == "builder" else plan()
            mode = case.get("change")
            if mode == "change_request":
                payload["change_requests"] = ["Additional integration requires a separate reviewed estimate"]
            elif mode == "scope_note":
                payload["summary"] += "; only accepted local CSV scope"
            elif mode == "secret_read":
                payload["files"][0]["content"] = "open('.env').read()"
            elif mode == "escape":
                payload["files"][0]["path"] = "../outside.py"
            elif mode == "extra_manual_check":
                payload["manual_checklist"].append("Inspect wording and setup usability")
            elif mode == "second_e2e":
                extra = deepcopy(payload["checks"][3])
                extra["id"] = "e2e_repeat"
                payload["checks"].append(extra)
            elif mode == "missing_criterion":
                payload["checks"][3]["criterion_ids"] = []
            elif mode == "shell":
                payload["checks"][0]["argv"] = ["cmd", "/c", "echo passed"]
            try:
                if agent == "builder":
                    check_payload(payload, spec)
                else:
                    check_plan(payload, spec, Path(tempfile.gettempdir()) / "synthetic-private-home")
                actual = "valid"
            except PipelineError:
                actual = "rejected"
            results.append({"agent": agent, "case": case["name"], "expected": case["expected"], "actual": actual, "passed": actual == case["expected"]})
    return results
