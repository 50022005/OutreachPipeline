import json
from datetime import datetime, timezone

import pytest

from core.ledger.budgets import reserve, settle
from core.orchestrator.config import PipelineError
from core.router.dispatch import dispatch, read_inputs
from core.runners.adapters import CLIAdapter, Result, parse_codex_events


LIMITS = {"run": 100, "project": 200, "day": 300, "week": 500}


def booking(db, ident, project="project", tokens=100, limits=None, **kwargs):
    return reserve(db, ident, "test", project, "fake", "confirmed-model", tokens, LIMITS if limits is None else limits, **kwargs)


def test_unknown_budget_blocks_dispatch(db):
    with pytest.raises(PipelineError, match="Configure"):
        booking(db, "a", limits={})


def test_reservation_counts_pending_and_unknown_usage(db):
    booking(db, "a")
    settle(db, "a", "timeout")
    warnings = booking(db, "b")
    assert any("project" in warning for warning in warnings)
    with pytest.raises(PipelineError, match="project"):
        booking(db, "c", tokens=1)
    assert db.execute("SELECT estimated FROM token_ledger WHERE run_id='a'").fetchone()[0] == 1


def test_usage_releases_unused_reservation_and_cannot_double_settle(db):
    booking(db, "a")
    settle(db, "a", "completed", input_tokens=10, output_tokens=20)
    booking(db, "b")
    assert db.execute("SELECT SUM(charged_tokens) FROM token_ledger").fetchone()[0] == 130
    with pytest.raises(PipelineError, match="already settled"):
        settle(db, "a", "completed", input_tokens=0, output_tokens=0)


def test_day_and_week_budgets_span_projects(db):
    for number in range(3):
        booking(db, str(number), project=str(number))
    with pytest.raises(PipelineError, match="day"):
        booking(db, "next", project="other", tokens=1)


def test_week_budget_across_days(db):
    for number in range(5):
        booking(db, str(number), project=str(number), now=datetime(2026, 11, 23 + number, tzinfo=timezone.utc))
    with pytest.raises(PipelineError, match="week"):
        booking(db, "next", project="other", tokens=1, now=datetime(2026, 11, 28, tzinfo=timezone.utc))


def test_over_reservation_is_reported(db):
    booking(db, "a")
    with pytest.raises(PipelineError, match="exceeded reservation"):
        settle(db, "a", "completed", input_tokens=101, output_tokens=0)
    assert db.execute("SELECT charged_tokens FROM token_ledger").fetchone()[0] == 101
    with pytest.raises(PipelineError, match="halted"):
        booking(db, "b")


class FakeRunner:
    capabilities = {"structured_output"}

    def __init__(self, name, outputs):
        self.name = name
        self.outputs = list(outputs)
        self.calls = 0

    def run(self, *args):
        self.calls += 1
        value = self.outputs.pop(0)
        if isinstance(value, Exception):
            raise value
        return Result(value, 0, 1, 1, "fake transcript")


def route(db, tmp_path, runners, **overrides):
    options = dict(agent="smoke", project="test", spec="Return JSON", schema={"type": "object", "required": ["ok"], "properties": {"ok": {"const": True}}},
                   input_paths=[], input_root=tmp_path, tier="fast", models={"fast": {r.name: "model-" + r.name for r in runners}},
                   runners=runners, limits={k: 1000 for k in LIMITS}, token_limit=100,
                   runs_root=tmp_path / "runs", capabilities=["structured_output"], allow_external=True)
    options.update(overrides)
    return dispatch(db, **options)


def test_schema_repair_is_bounded_and_audited(db, tmp_path):
    runner = FakeRunner("one", ['{"bad":true}', '{"ok":true}'])
    result = route(db, tmp_path, [runner])
    assert runner.calls == 2
    assert json.loads(__import__("pathlib").Path(result["output_path"]).read_text()) == {"ok": True}
    assert db.execute("SELECT COUNT(*) FROM agent_runs").fetchone()[0] == 2
    contexts = db.execute("SELECT * FROM run_context").fetchall()
    assert len(contexts) == 2 and all(r["tier"] == "fast" and r["workflow"] == "doctor" for r in contexts)
    assert sum(r["output_hash"] is not None for r in contexts) == 1


def test_fallback_and_exhaustion_are_bounded(db, tmp_path):
    one = FakeRunner("one", [PipelineError("unavailable")])
    two = FakeRunner("two", ['{"ok":true}'])
    route(db, tmp_path, [one, two])
    assert one.calls == two.calls == 1
    bad = FakeRunner("bad", ["bad", "still bad"])
    with pytest.raises(PipelineError, match="No runner produced"):
        route(db, tmp_path, [bad])
    assert bad.calls == 2


def test_independence_is_enforced_when_requested(db, tmp_path):
    runner = FakeRunner("builder_runner", ['{"ok":true}'])
    with pytest.raises(PipelineError, match="independence"):
        route(db, tmp_path, [runner], exclude_runner="builder_runner")
    assert runner.calls == 0


def test_proposed_agent_cannot_execute(db, tmp_path):
    runner = FakeRunner("one", [])
    with pytest.raises(PipelineError, match="activated"):
        route(db, tmp_path, [runner], agent="scout")
    assert runner.calls == 0


def test_dry_run_and_opt_in_never_launch_runner_or_reserve(db, tmp_path):
    runner = FakeRunner("one", [])
    assert route(db, tmp_path, [runner], dry_run=True)["dry_run"]
    with pytest.raises(PipelineError, match="opt-in"):
        route(db, tmp_path, [runner], allow_external=False)
    assert runner.calls == 0
    assert db.execute("SELECT COUNT(*) FROM token_ledger").fetchone()[0] == 0


def test_secret_and_escaping_input_paths_rejected(tmp_path):
    for path in (tmp_path / ".env", tmp_path.parent / "outside.md"):
        with pytest.raises(PipelineError, match="staged"):
            read_inputs([path], tmp_path)


def test_unverified_runner_cannot_start():
    with pytest.raises(PipelineError, match="verify"):
        CLIAdapter("claude_code", {}).ready()
    with pytest.raises(PipelineError, match="quota"):
        CLIAdapter("codex", {"authenticated": True, "verified_at": "confirmed"}).ready()


def test_codex_event_usage_parser():
    assert parse_codex_events('noise\n{"type":"turn.completed","usage":{"input_tokens":12,"output_tokens":3}}') == (12, 3)
    assert parse_codex_events("unknown") == (None, None)
    event = '{"type":"turn.completed","usage":{"input_tokens":12,"output_tokens":3}}'
    assert parse_codex_events(event + "\n" + event) == (24, 6)
