import json
from pathlib import Path
import subprocess
import sys

from core.builds.repository import process_env
from core.orchestrator.config import PipelineError


def suite(root):
    try:
        done = subprocess.run([sys.executable, "-I", str(Path(__file__).with_name("worker.py")), str(root)],
                              env=process_env(), capture_output=True, text=True, encoding="utf-8", timeout=60, shell=False)
        result = json.loads(done.stdout)
    except (OSError, subprocess.TimeoutExpired, ValueError):
        raise PipelineError("Trusted deterministic evaluation failed; inspect proposal inputs") from None
    if done.returncode or result.get("passed") != result.get("total"):
        raise PipelineError("Deterministic eval regression; proposal cannot advance")
    keys = [(c["agent"], c["case"]) for c in result["cases"]]
    if len(keys) != len(set(keys)):
        raise PipelineError("Duplicate eval case identities cannot mask regressions")
    return result


def compare(before, after):
    old = {(c["agent"], c["case"]) for c in before["cases"]}
    new = {(c["agent"], c["case"]) for c in after["cases"] if c["passed"]}
    if not old <= new:
        raise PipelineError("Existing eval coverage was removed or regressed")
    return {"baseline_passed": before["passed"], "candidate_passed": after["passed"], "no_regression": True,
            "mode": "deterministic contracts only; model quality and live token impact unmeasured"}
