"""Offline synthetic specification contracts; never a model quality score."""
import json
from contextlib import closing
from pathlib import Path
import tempfile

from core.orchestrator.config import ROOT, Paths, PipelineError
from core.orchestrator.database import connect, migrate
from core.solution.synthetic import interested
from core.solution.validation import price, validate_spec


def evaluate():
    cases = json.loads((ROOT / "agents/architect/evals/cases.json").read_text(encoding="utf-8"))["cases"]
    results = []
    for case in cases:
        with tempfile.TemporaryDirectory(prefix="pipeline-architect-eval-") as directory:
            paths = Paths.resolve(Path(directory) / "private", Path(directory) / "projects")
            paths.home.mkdir()
            migrate(paths.db)
            with closing(connect(paths.db)) as db:
                _, _, _, config, _, payload = interested(db, paths)
                if "minimum_cents" in case:
                    config["offer_ranges"]["dashboard"]["min_cents"] = case["minimum_cents"]
                    payload["quote"]["amount_cents"] = price(payload, config)
                if "decision" in case:
                    payload["decision"] = case["decision"]
                if "stack" in case:
                    payload["architecture"]["stack"] = case["stack"]
                if case.get("fabricated"):
                    payload["in_scope"][0]["references"][0]["quote"] = "An invented client requirement"
                try:
                    actual = "blocked" if validate_spec(db, payload, config)["blockers"] else "ready"
                except PipelineError:
                    actual = "rejected"
                results.append({"agent": "architect", "case": case["name"], "expected": case["expected"],
                                "actual": actual, "passed": actual == case["expected"]})
    return results
