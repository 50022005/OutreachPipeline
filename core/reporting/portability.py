"""Background-runner acceptance is separate from normal current-chat operation."""
from pathlib import Path
import os

from core.ledger.budgets import validate_limits
from core.orchestrator.config import PipelineError
from core.router.dispatch import dispatch
from core.runners.adapters import CLIAdapter


SCHEMA = {"type": "object", "properties": {"ok": {"const": True}}, "required": ["ok"], "additionalProperties": False}


def preflight(models, budgets, *, names=None):
    ready, blocked = [], {}
    selected = names or list(models.get("runners", {}))
    if len(selected) != len(set(selected)):
        raise PipelineError("Select distinct runner names")
    for name in selected:
        settings = models.get("runners", {}).get(name)
        if not settings:
            blocked[name] = "Runner not configured"
            continue
        if not models.get("tiers", {}).get("fast", {}).get(name):
            blocked[name] = "Fast-tier model mapping missing"
            continue
        adapter = CLIAdapter(name, settings)
        try:
            binary = adapter.ready()
            ceiling = settings.get("quota_tokens")
            if not isinstance(ceiling, int) or isinstance(ceiling, bool) or not 0 < ceiling <= budgets.get("run", 0):
                raise PipelineError("Verified per-call quota must fit the approved run budget")
            if "structured_output" not in adapter.capabilities:
                raise PipelineError("Structured output capability required")
            ready.append({"runner": name, "executable": os.path.normcase(str(Path(binary).resolve())), "model": models["tiers"]["fast"][name]})
        except (PipelineError, TypeError) as exc:
            blocked[name] = str(exc)
    issues = []
    if not models.get("verified_at"):
        issues.append("Background model mappings have not been verified")
    try:
        validate_limits(budgets)
    except PipelineError as exc:
        issues.append(str(exc))
    return {"profile": "optional_standalone_runners", "ready_runners": ready, "blocked": blocked, "issues": issues,
            "distinct_executables": len({r["executable"] for r in ready}), "credentials_read": False,
            "chat_mode": "Uses this open assistant and typed manual inputs; no standalone runner setup required",
            "live_cross_runner_acceptance": "not_run"}


def smoke(db, paths, models, budgets, *, allow_external=False, names=None, minimum=2, dry_run=False):
    if not isinstance(minimum, int) or not 1 <= minimum <= 4:
        raise PipelineError("Required runner count must be between 1 and 4")
    report = preflight(models, budgets, names=names)
    if dry_run:
        return {**report, "dry_run": True, "model_calls": 0}
    if not allow_external:
        raise PipelineError("Optional runner smoke tests spend tokens; pass --allow-external with approved quotas/budgets")
    if report["issues"] or len(report["ready_runners"]) < minimum or report["distinct_executables"] < minimum:
        raise PipelineError("Not enough independently configured background runners; chat mode remains available. Inspect report portability; no model was invoked")
    results = {}
    # Every candidate is checked before any paid invocation. Same task/schema for all.
    for row in report["ready_runners"]:
        name = row["runner"]
        results[name] = dispatch(db, agent="smoke", project="doctor", spec='Return {"ok":true}. Do not call tools.', schema=SCHEMA,
            input_paths=[], input_root=paths.home / "inputs", tier="fast", models=models["tiers"],
            runners=[CLIAdapter(name, models["runners"][name])], limits=budgets, token_limit=budgets["run"], runs_root=paths.home / "runs", capabilities=["structured_output"], allow_external=True)
    return {"profile": "optional_standalone_runners", "live_cross_runner_acceptance": "passed" if len(results) >= 2 else "single_runner_only", "results": results,
            "fresh_machine_verified": False, "note": "Successful calls establish schema compatibility here; they do not prove a fresh-machine test"}
