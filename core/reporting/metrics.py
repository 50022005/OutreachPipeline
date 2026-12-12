from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
import statistics

from core.orchestrator.config import PipelineError


STAGES = ("scouted", "qualified", "approved", "sent", "replied", "interested", "quoted", "delivered", "won")
AUTOMATED = {"out_of_office", "auto_reply", "hard_bounce", "soft_bounce"}


def moment(value, *, user=False):
    if isinstance(value, datetime):
        dt = value
    else:
        try:
            dt = datetime.fromisoformat(value)
        except (ValueError, TypeError):
            raise PipelineError("Report time must be an ISO date or timestamp") from None
    if dt.tzinfo is None:
        if user and len(str(value)) > 10:
            raise PipelineError("Report timestamps require a timezone; date-only values use UTC midnight")
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def period(*, since=None, until=None, as_of=None, days=None):
    now = moment(as_of, user=True) if as_of else datetime.now(timezone.utc)
    end = moment(until, user=True) if until else now
    start = moment(since, user=True) if since else end - timedelta(days=days) if days else None
    if end > now or start and start >= end:
        raise PipelineError("Report interval must be nonempty and cannot end after as-of")
    return start, end, now


def in_window(when, start, end):
    return when < end and (start is None or when >= start)


def timestamps(db, end):
    events, invalid = defaultdict(list), 0
    for row in db.execute("SELECT * FROM audit_events WHERE action='transition' ORDER BY id"):
        try:
            at = moment(row["created_at"])
            data = json.loads(row["details"])
            if at < end and "from" in data and "to" in data:
                events[row["entity_id"]].append((at, row["id"], data["from"], data["to"]))
        except (PipelineError, ValueError):
            invalid += 1
    for values in events.values():
        values.sort()
    return events, invalid


def funnel(db, start, end):
    facts = {stage: {} for stage in STAGES}
    events, invalid = timestamps(db, end)
    def add(stage, ident, value):
        nonlocal invalid
        try:
            at = moment(value)
            if at < end and (ident not in facts[stage] or at < facts[stage][ident]):
                facts[stage][ident] = at
        except PipelineError:
            invalid += 1
    for row in db.execute("SELECT s.lead_id,l.created_at FROM scout_intake s JOIN leads l ON l.id=s.lead_id"):
        add("scouted", row["lead_id"], row["created_at"])
    for lead, rows in events.items():
        for at, _, _, target in rows:
            if target in {"qualified", "interested", "quoted", "delivered"}:
                add(target, lead, at)
            elif target == "closed_won":
                add("won", lead, at)
    for row in db.execute("SELECT entity_id,decided_at FROM approvals WHERE gate='G1' AND decision='approved'"):
        add("approved", row["entity_id"], row["decided_at"])
    for row in db.execute("SELECT lead_id,sent_at FROM emails WHERE kind='initial' AND status='sent' AND sent_at IS NOT NULL"):
        add("sent", row["lead_id"], row["sent_at"])
    for row in db.execute("SELECT r.lead_id,r.received_at,r.classification FROM replies r JOIN inbox_messages i ON i.reply_id=r.id AND i.disposition='linked'"):
        if row["classification"] not in AUTOMATED:
            add("replied", row["lead_id"], row["received_at"])
    for row in db.execute("SELECT s.lead_id,c.confirmed_at FROM quote_confirmations c JOIN specs s ON s.id=c.spec_id"):
        add("quoted", row["lead_id"], row["confirmed_at"])
    for row in db.execute("SELECT b.lead_id,c.created_at FROM delivery_confirmations c JOIN builds b ON b.id=c.build_id"):
        add("delivered", row["lead_id"], row["created_at"])
    contacted = {lead: at for lead, at in facts["sent"].items() if in_window(at, start, end)}
    replied = {lead for lead, sent in contacted.items() if lead in facts["replied"] and facts["replied"][lead] >= sent}
    # Use all real replies when an earlier pre-contact capture exists for the same lead.
    for row in db.execute("SELECT r.lead_id,r.received_at,r.classification FROM replies r JOIN inbox_messages i ON i.reply_id=r.id AND i.disposition='linked'"):
        try:
            at = moment(row["received_at"])
            if row["lead_id"] in contacted and row["classification"] not in AUTOMATED and contacted[row["lead_id"]] <= at < end:
                replied.add(row["lead_id"])
        except PipelineError:
            pass
    spans, ages = defaultdict(list), []
    for row in db.execute("SELECT id,status,created_at FROM leads"):
        try:
            entry, state = moment(row["created_at"]), "new"
        except PipelineError:
            invalid += 1
            continue
        if entry >= end:
            continue
        for at, _, old, new in events.get(row["id"], []):
            if old == state and at >= entry and in_window(at, start, end):
                spans[old].append((at - entry).total_seconds())
            entry, state = at, new
        age = (end - entry).total_seconds() if state == row["status"] else None
        ages.append({"lead_id": row["id"], "state": row["status"], "seconds": age,
                     "provenance": "timestamped transition/creation" if age is not None else "state entry unrecorded"})
    return {"activity": {k: sum(in_window(at, start, end) for at in v.values()) for k, v in facts.items()},
            "ever_reached_before_cutoff": {k: len(v) for k, v in facts.items()},
            "current_states_at_read_time": dict(Counter(r["status"] for r in db.execute("SELECT status FROM leads"))),
            "reply_rate": {"contacted_cohort": len(contacted), "unique_real_repliers": len(replied), "value": len(replied) / len(contacted) if contacted else None,
                           "definition": "Initial emails first confirmed sent in this interval; captured real replies after contact and before cutoff. Auto notices and bounces excluded; stops/declines included."},
            "time_per_stage": {k: {"completed_spans": len(v), "mean_seconds": statistics.mean(v), "median_seconds": statistics.median(v)} for k, v in spans.items()},
            "state_ages": ages, "invalid_timestamps": invalid,
            "notes": ["Activity counts first reached stage per lead in interval, not a monotonic conversion cohort.",
                      "No later status is used to invent earlier stage history. Current state counts are live, not reconstructed history.",
                      "Stage time is recorded wall-clock elapsed time, not labor hours. Missing transitions leave state age unknown."]}


def token_rows(db, end, start=None):
    output = []
    for row in db.execute("SELECT a.*,t.input_tokens,t.output_tokens,t.reserved_tokens,t.charged_tokens,t.cost,t.estimated,t.settled,c.tier,c.workflow,c.agent_version,c.context_bytes,c.output_hash,c.cost_currency FROM agent_runs a LEFT JOIN token_ledger t ON t.run_id=a.id LEFT JOIN run_context c ON c.run_id=a.id ORDER BY a.started_at,a.id"):
        try:
            if in_window(moment(row["started_at"]), start, end):
                output.append(dict(row))
        except PipelineError:
            continue
    return output


def spend(rows):
    known = [r for r in rows if r["cost"] is not None]
    currencies = {r["cost_currency"] for r in rows}
    complete = bool(rows) and len(known) == len(rows) and len(currencies) == 1 and None not in currencies
    partial = defaultdict(Decimal)
    for row in known:
        partial[row["cost_currency"] or "unrecorded_unit"] += Decimal(str(row["cost"]))
    return {"known_cost_subtotals": {k: str(v) for k, v in partial.items()}, "unknown_cost_runs": len(rows) - len(known),
            "missing_currency_runs": sum(r["cost_currency"] is None for r in rows),
            "total_cost": str(sum((Decimal(str(r["cost"])) for r in rows), Decimal(0))) if complete else None,
            "currency": next(iter(currencies)) if complete else None,
            "complete": complete}


def tokens(db, start, end, activity):
    rows = token_rows(db, end, start)
    groups = defaultdict(list)
    for row in rows:
        groups[tuple(row[k] for k in ("agent", "workflow", "tier", "outcome", "runner", "model"))].append(row)
    def totals(items):
        return {"runs": len(items), "charged_tokens": sum(r["charged_tokens"] or 0 for r in items),
                "measured_tokens": sum((r["input_tokens"] or 0) + (r["output_tokens"] or 0) for r in items if r["estimated"] == 0),
                "estimated_or_reserved_tokens": sum(r["charged_tokens"] or 0 for r in items if r["estimated"] != 0),
                "unsettled_runs": sum(r["settled"] != 1 for r in items), "missing_ledger_runs": sum(r["charged_tokens"] is None for r in items), **spend(items)}
    result = {"totals": totals(rows), "groups": [{**dict(zip(("agent", "workflow", "tier", "outcome", "runner", "model"), key)), **totals(value)} for key, value in groups.items()],
              "unrecorded_provenance_runs": sum(r["tier"] is None or r["workflow"] is None for r in rows), "cost_per_outcome": {}}
    workflow_rows = [r for r in rows if r["workflow"] == "stella-outreach"]
    cost = spend(workflow_rows)
    for stage in ("qualified", "replied", "delivered"):
        count = activity[stage]
        result["cost_per_outcome"][stage] = {"outcomes": count, "amount": str(Decimal(cost["total_cost"]) / count) if cost["complete"] and not result["unrecorded_provenance_runs"] and count else None,
                                             "currency": cost["currency"], "definition": "Recorded workflow model spend in interval / first milestone reaches in interval; not a causal acquisition or full business cost"}
    result["usage_note"] = "Hosted chat usage is not available from the local ledger. Manual/current-chat assistance is unmetered here; it is never reported as free or as quota-enforced runner usage. Legacy tier/workflow/currency remain unrecorded."
    chat_rows, applied = [], 0
    for row in db.execute("SELECT created_at,applied_at,result FROM assist_packets"):
        try:
            if in_window(moment(row["created_at"]), start, end):
                chat_rows.append(row)
            if row["applied_at"] and in_window(moment(row["applied_at"]), start, end):
                applied += 1
        except PipelineError:
            continue
    result["chat_assistance"] = {"prepared_tasks": len(chat_rows), "validated_tasks": applied, "tokens": None, "cost": None, "hard_quota_enforced_by_engine": False}
    return result


def budget_view(db, end, limits):
    rows = token_rows(db, end)
    day = end.replace(hour=0, minute=0, second=0, microsecond=0)
    week = day - timedelta(days=day.weekday())
    values = {"day": sum(r["charged_tokens"] or 0 for r in rows if moment(r["started_at"]) >= day),
              "week": sum(r["charged_tokens"] or 0 for r in rows if moment(r["started_at"]) >= week),
              "run": max((r["charged_tokens"] or 0 for r in rows), default=0)}
    projects = defaultdict(int)
    for row in rows:
        projects[row["project"]] += row["charged_tokens"] or 0
    values["project"] = max(projects.values(), default=0)
    output = {}
    for key, value in values.items():
        limit = limits.get(key)
        valid = isinstance(limit, int) and not isinstance(limit, bool) and limit > 0
        output[key] = {"charged_tokens": value, "limit": limit if valid else None,
                       "fraction": value / limit if valid else None,
                       "state": "unconfigured" if not valid else "at_cap" if value >= limit else "warning" if value >= limit * .8 else "within_limit"}
    return output


def _snapshot(db, *, limits=None, since=None, until=None, as_of=None, days=None):
    start, end, now = period(since=since, until=until, as_of=as_of, days=days)
    funnel_result = funnel(db, start, end)
    return {"as_of": now.isoformat(), "interval": {"since": start.isoformat() if start else None, "until_exclusive": end.isoformat(), "timezone": "UTC"},
            "funnel": funnel_result, "tokens": tokens(db, start, end, funnel_result["activity"]), "budgets": budget_view(db, now, limits or {}),
            "scope": "Private database facts; does not read credentials, mailboxes, raw lead folders, or work repositories"}


def snapshot(db, **kwargs):
    own = not db.in_transaction
    if own:
        db.execute("BEGIN")
    try:
        return _snapshot(db, **kwargs)
    finally:
        if own:
            db.rollback()  # Close a read-only snapshot, without touching caller-owned transactions.
