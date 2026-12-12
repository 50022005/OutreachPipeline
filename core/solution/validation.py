from decimal import Decimal, ROUND_HALF_UP
import hashlib
import json
import re

from core.orchestrator.config import ROOT, PipelineError, load_yaml
from core.orchestrator.workflow import approval_fingerprint, entity, is_suppressed, require_approval
from core.outreach.drafts import home_of
from core.research.pages import clean
from core.solution.contracts import SPEC, validate


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def configuration(db):
    path = home_of(db) / "config/solution.yaml"
    return load_yaml(path if path.is_file() else ROOT / "config/solution.yaml")


def thread(db, lead_id):
    return {"emails": [dict(r) for r in db.execute("SELECT * FROM emails WHERE lead_id=? ORDER BY rowid", (lead_id,))],
            "replies": [dict(r) for r in db.execute("SELECT * FROM replies WHERE lead_id=? AND (classification IS NULL OR classification NOT IN ('out_of_office','auto_reply')) ORDER BY rowid", (lead_id,))]}


def thread_hash(db, lead_id, *, acceptance=False):
    value = thread(db, lead_id)
    if acceptance:
        return digest(value["replies"])
    value["emails"] = [{k: v for k, v in email.items() if k not in {"status", "sent_at", "scheduled_at"}} for email in value["emails"]]
    return digest(value)


def reference_value(db, lead_id, ref):
    table, field = ("evidence", "quote") if ref["kind"] == "evidence" else ("replies", "raw_body")
    row = db.execute(f"SELECT * FROM {table} WHERE id=? AND lead_id=?", (ref["id"], lead_id)).fetchone()
    if not row or clean(ref["quote"]) not in clean(row[field]):
        raise PipelineError("Spec reference is not an exact excerpt from this lead's evidence/thread")
    if ref["kind"] == "reply" and row["classification"] in {"unsubscribe", "not_interested", "spam_complaint", "hard_bounce", "soft_bounce", "out_of_office", "auto_reply"}:
        raise PipelineError("Safety/automated messages cannot establish client scope or answers")
    if ref["kind"] == "reply":
        capture = db.execute("SELECT normalized,content_hash FROM inbox_messages WHERE reply_id=? AND disposition='linked'", (ref["id"],)).fetchone()
        if not capture or clean(ref["quote"]) not in clean(json.loads(capture["normalized"])["new_text"]):
            raise PipelineError("Client requirements/answers must come from new unquoted captured reply text")
        return {"reply": dict(row), "capture": dict(capture)}
    return dict(row)


def price(payload, config):
    """Return an integer-cent estimate only from explicit human pricing inputs."""
    offer_range = config.get("offer_ranges", {}).get(payload["offer_id"])
    rate = config.get("hourly_rate_cents")
    if not offer_range or rate is None or not payload["milestones"]:
        return None
    if (isinstance(rate, bool) or not isinstance(rate, int) or rate <= 0 or not isinstance(offer_range, dict)
            or any(isinstance(offer_range.get(k), bool) or not isinstance(offer_range.get(k), int) or offer_range[k] <= 0 for k in ("min_cents", "max_cents"))
            or offer_range["min_cents"] > offer_range["max_cents"]):
        raise PipelineError("Configure positive integer-cent rates and an ordered offer price range")
    hours = sum((Decimal(str(m["hours"])) for m in payload["milestones"]), Decimal(0))
    raw = int((hours * rate).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    if raw > offer_range["max_cents"]:
        raise PipelineError("Estimated work exceeds the configured offer price range; reduce scope or decline")
    return max(raw, offer_range["min_cents"])


def validate_spec(db, payload, config):
    try:
        json.dumps(payload, allow_nan=False)
    except ValueError:
        raise PipelineError("Spec estimates cannot contain non-finite numbers") from None
    validate(payload, SPEC)
    lead = entity(db, "lead", payload["lead_id"])
    if is_suppressed(db, lead):
        raise PipelineError("Suppressed leads cannot receive specifications or quotes")
    require_approval(db, "G1", "lead", lead["id"])
    match = db.execute("SELECT * FROM matches WHERE lead_id=? AND offer_id=?", (lead["id"], payload["offer_id"])).fetchone()
    offer = next((o for o in load_yaml(ROOT / "workflows/stella-outreach/offers.yaml")["offers"] if o["id"] == payload["offer_id"]), None)
    if not match or not offer:
        raise PipelineError("Spec must match one approved offer for this lead")
    if payload["quote"]["currency"] != config.get("currency"):
        raise PipelineError("Quote currency must match the human pricing configuration")
    bindings = {"g1": approval_fingerprint(db, "lead", lead), "references": {}}
    refs = list(payload["problem"]["references"])
    for item in payload["in_scope"]:
        refs += item["references"]
    for question in payload["client_questions"]:
        if question["answer"]:
            answer = question["answer"]
            if answer["reference"]["kind"] != "reply" or clean(answer["text"]) != clean(answer["reference"]["quote"]):
                raise PipelineError("Client answers must be exact, attributed excerpts from captured replies")
            refs.append(answer["reference"])
    for ref in refs:
        value = reference_value(db, lead["id"], ref)
        bindings["references"][ref["kind"] + ":" + ref["id"]] = digest(value)
    ids = {}
    for key in ("in_scope", "acceptance_criteria", "milestones", "client_questions"):
        values = [item["id"] for item in payload[key]]
        if len(values) != len(set(values)):
            raise PipelineError("Spec item identifiers must be unique within each section")
        ids[key] = set(values)
    if any(c["scope_id"] not in ids["in_scope"] for c in payload["acceptance_criteria"]):
        raise PipelineError("Acceptance criteria must reference in-scope item IDs")
    if any(set(m["scope_ids"]) - ids["in_scope"] for m in payload["milestones"]):
        raise PipelineError("Milestones cannot add unapproved scope IDs")
    if ids["in_scope"] - {c["scope_id"] for c in payload["acceptance_criteria"]}:
        raise PipelineError("Every in-scope item needs testable acceptance criteria")
    serialized = json.dumps({k: payload[k] for k in ("in_scope", "architecture", "milestones")})
    if re.search(r"core/(?:constitution|guards)|bypass.{0,30}G[1-5]|disable.{0,30}(?:human gate|approval)|delete.{0,30}audit logs", serialized, re.I):
        raise PipelineError("A client specification cannot modify pipeline rules or protected paths")
    if re.search(r"(?:api[_-]?key|password|access[_-]?token|secret)\s*[=:]\s*[^\s\"',}]+", json.dumps(payload), re.I):
        raise PipelineError("Spec must describe credential requirements, never contain secret values")
    blockers = []
    def scope_limit(message):
        if payload["decision"] == "draft":
            raise PipelineError(message)
        blockers.append(message)
    if payload["decision"] != "draft":
        blockers.append("Scope is a reduction/decline proposal, not an approvable delivery specification")
    blockers += ["Client answer required: " + q["id"] for q in payload["client_questions"] if q["blocking"] and not q["answer"]]
    architecture = payload["architecture"]
    if not architecture["stack"]:
        blockers.append("Technology stack is not confirmed")
    if set(architecture["stack"]) - set(config.get("allowed_stack", [])):
        scope_limit("Architecture is outside the human-approved agency stack")
    for field in ("data_model", "hosting", "auth"):
        if re.search(r"\b(TODO|TBD|unknown|to be confirmed)\b", architecture[field], re.I):
            blockers.append("Architecture detail is unresolved: " + field)
    if not payload["milestones"]:
        blockers.append("Delivery milestones and estimates are missing")
    if ids["in_scope"] - {s for m in payload["milestones"] for s in m["scope_ids"]}:
        blockers.append("Every scope item needs a delivery milestone")
    days = sum(m["calendar_days"] for m in payload["milestones"])
    max_days = max(int(n) for n in re.findall(r"\d+", offer["timeline"])) * (7 if "week" in offer["timeline"] else 1)
    if days > max_days:
        scope_limit("Estimated delivery exceeds the approved offer timeline; reduce scope or decline")
    hours = sum((Decimal(str(m["hours"])) for m in payload["milestones"]), Decimal(0))
    capacity = config.get("daily_capacity_hours")
    if capacity is None:
        blockers.append("Human delivery capacity has not been configured")
    elif isinstance(capacity, bool) or not isinstance(capacity, (int, float)) or not 0 < capacity <= 24:
        raise PipelineError("Daily delivery capacity must be positive and no more than 24 hours")
    elif hours > Decimal(str(capacity)) * days:
        scope_limit("Estimated hours exceed configured delivery capacity for this plan")
    try:
        calculated = price(payload, config)
    except PipelineError as exc:
        if payload["decision"] == "draft":
            raise
        blockers.append(str(exc))
        calculated = None
    if calculated is None:
        blockers.append("Human offer pricing/rate or estimates are missing")
    if payload["quote"]["amount_cents"] is None:
        blockers.append("Quote amount is unknown")
    elif calculated is None or payload["quote"]["amount_cents"] != calculated:
        raise PipelineError("Quote must equal the configured rate/estimate calculation within the offer range")
    return {"bindings": bindings, "blockers": blockers, "hours": str(hours), "calendar_days": days,
            "calculated_amount_cents": calculated, "hourly_rate_cents": config.get("hourly_rate_cents"), "pricing_hash": digest(config)}
