from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from threading import Barrier

import pytest

from core.ledger.budgets import reserve
from core.orchestrator.config import PipelineError
from core.orchestrator.database import connect
from core.orchestrator.scheduler import next_followup


def test_followup_schedule_preserves_timezone_and_stops_at_three():
    assert next_followup("2026-12-01T10:00:00+05:00", 0) == {
        "sequence": 1, "scheduled_at": "2026-12-05T10:00:00+05:00", "requires_approval": True}
    assert next_followup("2026-12-01T10:00:00+05:00", 3) is None
    with pytest.raises(PipelineError, match="four days"):
        next_followup("2026-12-01T10:00:00+05:00", 1, spacing_days=1)
    with pytest.raises(PipelineError, match="timezone"):
        next_followup("2026-12-01T10:00:00", 1)


def test_concurrent_reservations_cannot_overspend_project(db, paths):
    barrier = Barrier(2)
    def attempt(run_id):
        with connect(paths.db) as connection:
            barrier.wait(timeout=5)
            try:
                reserve(connection, run_id, "test", "same-project", "fake", "test-model", 100,
                        {"run": 100, "project": 100, "day": 1000, "week": 1000},
                        now=datetime(2026, 12, 1, tzinfo=timezone.utc))
                return "reserved"
            except PipelineError:
                return "blocked"
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(attempt, ("one", "two")))
    assert sorted(results) == ["blocked", "reserved"]
    assert db.execute("SELECT SUM(charged_tokens) FROM token_ledger").fetchone()[0] == 100
