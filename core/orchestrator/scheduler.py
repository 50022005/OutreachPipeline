from datetime import datetime, timedelta

from core.orchestrator.config import PipelineError


def next_followup(last_sent_at, previous_count, *, spacing_days=4):
    if not isinstance(previous_count, int) or not 0 <= previous_count <= 3:
        raise PipelineError("Invalid follow-up count")
    if previous_count == 3:
        return None
    if not isinstance(spacing_days, int) or spacing_days < 4:
        raise PipelineError("Follow-ups require at least four days")
    sent = datetime.fromisoformat(last_sent_at)
    if sent.tzinfo is None:
        raise PipelineError("Scheduled messages require timezone-aware timestamps")
    return {"sequence": previous_count + 1, "scheduled_at": (sent + timedelta(days=spacing_days)).isoformat(),
            "requires_approval": True}
