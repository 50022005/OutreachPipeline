from datetime import datetime, timedelta, timezone
import math

from core.orchestrator.config import PipelineError
from core.orchestrator.database import transaction
from core.orchestrator.workflow import audit


LEVELS = ("run", "project", "day", "week")


def validate_limits(limits):
    for level in LEVELS:
        value = limits.get(level)
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise PipelineError(f"Configure a positive token budget for {level}")


def reserve(db, run_id, agent, project, runner, model, tokens, limits, *, now=None):
    validate_limits(limits)
    if isinstance(tokens, bool) or not isinstance(tokens, int) or tokens <= 0:
        raise PipelineError("Reservation must be a positive integer")
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    week = day - timedelta(days=day.weekday())
    warnings = []
    with transaction(db):
        if db.execute("SELECT 1 FROM token_ledger WHERE charged_tokens>reserved_tokens LIMIT 1").fetchone():
            raise PipelineError("Dispatch halted after a runner exceeded its reservation; human investigation required")
        if db.execute("SELECT 1 FROM agent_runs WHERE id=?", (run_id,)).fetchone():
            raise PipelineError("Run ID already reserved; use a fresh ID for each invocation")
        used = {"run": 0}
        for level, where, params in (
            ("project", "a.project=?", (project,)),
            ("day", "a.started_at>=?", (day.isoformat(),)),
            ("week", "a.started_at>=?", (week.isoformat(),)),
        ):
            used[level] = db.execute(f"SELECT COALESCE(SUM(t.charged_tokens),0) FROM token_ledger t JOIN agent_runs a ON a.id=t.run_id WHERE {where}", params).fetchone()[0]
        for level in LEVELS:
            if used[level] + tokens > limits[level]:
                raise PipelineError(f"{level} token budget exhausted; human approval/configuration needed")
            if used[level] + tokens >= limits[level] * .8:
                warnings.append(f"{level} budget at or above 80%")
        db.execute("INSERT INTO agent_runs(id,agent,project,runner,model,started_at) VALUES(?,?,?,?,?,?)", (run_id, agent, project, runner, model, now.isoformat()))
        db.execute("INSERT INTO token_ledger(run_id,reserved_tokens,charged_tokens) VALUES(?,?,?)", (run_id, tokens, tokens))
        audit(db, "budget_reserved", run_id, {"tokens": tokens, "warnings": warnings})
    return warnings


def settle(db, run_id, outcome, *, input_tokens=None, output_tokens=None, cost=None):
    for value in (input_tokens, output_tokens):
        if value is not None and (isinstance(value, bool) or not isinstance(value, int) or value < 0):
            raise PipelineError("Token usage must be non-negative integers")
    if cost is not None and (not isinstance(cost, (int, float)) or not math.isfinite(cost) or cost < 0):
        raise PipelineError("Cost must be a finite non-negative value or unknown")
    with transaction(db):
        entry = db.execute("SELECT * FROM token_ledger WHERE run_id=?", (run_id,)).fetchone()
        if not entry or entry["settled"]:
            raise PipelineError("Run missing or already settled")
        measured = input_tokens is not None and output_tokens is not None
        charged = input_tokens + output_tokens if measured else entry["reserved_tokens"]
        db.execute("UPDATE token_ledger SET input_tokens=?,output_tokens=?,charged_tokens=?,estimated=?,cost=?,settled=1 WHERE run_id=?", (input_tokens, output_tokens, charged, int(not measured), cost, run_id))
        db.execute("UPDATE agent_runs SET outcome=?,finished_at=? WHERE id=?", (outcome, datetime.now(timezone.utc).isoformat(), run_id))
        audit(db, "budget_settled", run_id, {"charged": charged, "estimated": not measured, "over_reservation": charged > entry["reserved_tokens"]})
    if charged > entry["reserved_tokens"]:
        raise PipelineError("Runner exceeded reservation; halt dispatch and investigate quota enforcement")
