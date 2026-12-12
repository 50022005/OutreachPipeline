import re

from core.orchestrator.config import PipelineError
from core.research.contracts import validate as validate


UNIT = {"type": "object", "properties": {
    "role": {"enum": ["observation", "proposal", "question", "close"]},
    "text": {"type": "string", "minLength": 1, "maxLength": 1200},
    "evidence_ids": {"type": "array", "items": {"type": "string", "minLength": 1}, "maxItems": 5, "uniqueItems": True},
    "excerpt": {"type": ["string", "null"], "maxLength": 800}},
    "required": ["role", "text", "evidence_ids", "excerpt"], "additionalProperties": False}
DRAFT = {"type": "object", "properties": {
    "lead_id": {"type": "string", "minLength": 1}, "kind": {"enum": ["initial", "followup"]},
    "sequence": {"type": "integer", "minimum": 0, "maximum": 3},
    "offer_id": {"type": "string", "minLength": 1},
    "subject": {"type": "string", "minLength": 1, "maxLength": 150},
    "units": {"type": "array", "items": UNIT, "minItems": 1, "maxItems": 6}},
    "required": ["lead_id", "kind", "sequence", "offer_id", "subject", "units"], "additionalProperties": False}
DRAFTS = {"type": "object", "properties": {"drafts": {"type": "array", "items": DRAFT, "minItems": 1, "maxItems": 50}},
          "required": ["drafts"], "additionalProperties": False}


def plain(value, label, *, multiline=False):
    if not isinstance(value, str) or not value.strip() or any(ord(c) < 32 and not (multiline and c == "\n") for c in value):
        raise PipelineError(f"{label} must be plain text without control characters")
    if re.search(r"<[^>]+>|!\[[^]]*\]\(|\*\*|\[[^]]+\]\(", value):
        raise PipelineError(f"{label} cannot contain HTML or Markdown formatting")
    return value.strip()


def identity(settings):
    values = {k: plain(settings.get(k), k) for k in ("sender", "agency", "contact_email", "postal_address")}
    if not re.fullmatch(r"[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+", values["contact_email"]):
        raise PipelineError("Configure a valid sender contact_email before drafting")
    return (f"{values['sender']} | {values['agency']}\n{values['contact_email']}\n{values['postal_address']}\n"
            "Not interested? Reply \"unsubscribe\" and I won't contact you again.")


def policy(settings):
    result = {}
    for key, maximum in (("max_new_per_day", 20), ("max_followups", 3)):
        value = settings.get(key, maximum)
        if isinstance(value, bool) or not isinstance(value, int) or not 0 < value <= maximum:
            raise PipelineError(f"{key} cannot exceed {maximum}")
        result[key] = value
    days = settings.get("followup_spacing_days", 4)
    if isinstance(days, bool) or not isinstance(days, int) or days < 4:
        raise PipelineError("Follow-up spacing must be at least four days")
    result["followup_spacing_days"] = days
    if settings.get("outbound_mode", "manual_export") != "manual_export" or settings.get("external_operations_enabled", False):
        raise PipelineError("Only manual export is supported; external sending is disabled")
    return result
