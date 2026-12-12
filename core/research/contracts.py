"""Strict intake and assessment contracts; snapshots remain explicitly attributed."""
import json
from pathlib import Path

import jsonschema

from core.orchestrator.config import PipelineError


TEXT = {"type": "string", "minLength": 1, "maxLength": 4000}
REFERENCE = {"type": "object", "properties": {"source_url": TEXT, "quote": {"type": "string", "minLength": 10, "maxLength": 1000}},
             "required": ["source_url", "quote"], "additionalProperties": False}
EVIDENCE = {"type": "object", "properties": {**REFERENCE["properties"], "claim": TEXT},
            "required": ["claim", "source_url", "quote"], "additionalProperties": False}
CANDIDATE = {"type": "object", "properties": {
    "company": {"type": "string", "minLength": 1, "maxLength": 200}, "website": TEXT,
    "country": {"type": ["string", "null"], "maxLength": 20},
    "size_estimate": {"type": ["integer", "null"], "minimum": 1, "maximum": 100000},
    "signal": EVIDENCE, "source_urls": {"type": "array", "items": TEXT, "maxItems": 6}},
    "required": ["company", "website", "signal"], "additionalProperties": False}
SOURCE = {"type": "object", "properties": {"url": TEXT,
    "text": {"type": "string", "minLength": 1, "maxLength": 100000}, "captured_at": TEXT},
    "required": ["url", "text", "captured_at"], "additionalProperties": False}
INTAKE = {"type": "object", "properties": {
    "candidates": {"type": "array", "items": CANDIDATE, "minItems": 1, "maxItems": 50},
    "sources": {"type": "array", "items": SOURCE, "maxItems": 100}},
    "required": ["candidates", "sources"], "additionalProperties": False}
COMPONENTS = ("problem_clarity", "evidence_strength", "offer_fit", "ability_to_pay", "delivery_ease")
ASSESSMENT = {"type": "object", "properties": {
    "decision": {"enum": ["qualified", "rejected"]}, "reasoning": TEXT,
    "offer_id": {"type": ["string", "null"]}, "problem_summary": TEXT,
    "confidence": {"type": "number", "minimum": 0, "maximum": 1},
    "evidence": {"type": "array", "items": EVIDENCE, "maxItems": 10},
    "country_evidence": {"anyOf": [REFERENCE, {"type": "null"}]},
    "size_evidence": {"anyOf": [REFERENCE, {"type": "null"}]},
    "contact_email": {"type": ["string", "null"], "maxLength": 254},
    "contact_source_url": {"type": ["string", "null"]},
    "scope_fit": {"type": "boolean"}, "estimated_days": {"type": ["integer", "null"], "minimum": 1},
    "disqualifiers": {"type": "array", "items": TEXT, "maxItems": 20},
    "score_components": {"type": "object", "properties": {name: {"type": "integer", "minimum": 0, "maximum": 20} for name in COMPONENTS},
                         "required": list(COMPONENTS), "additionalProperties": False}},
    "required": ["decision", "reasoning", "offer_id", "problem_summary", "confidence", "evidence",
                 "country_evidence", "size_evidence", "contact_email", "contact_source_url", "scope_fit",
                 "estimated_days", "disqualifiers", "score_components"], "additionalProperties": False}
ASSESSMENTS = {"type": "object", "properties": {"assessments": {"type": "object", "additionalProperties": ASSESSMENT}},
               "required": ["assessments"], "additionalProperties": False}
SCOUT_OUTPUT = {"type": "object", "properties": {
    "candidates": {"type": "array", "items": CANDIDATE, "maxItems": 50},
    "decision_reasons": {"type": "array", "items": TEXT, "minItems": 1}},
    "required": ["candidates", "decision_reasons"], "additionalProperties": False}


def validate(value, schema):
    try:
        jsonschema.Draft202012Validator(schema).validate(value)
    except jsonschema.ValidationError as exc:
        location = "/".join(str(p) for p in exc.absolute_path) or "root"
        raise PipelineError(f"Research input violates schema at {location} ({exc.validator})") from exc
    return value


def read_json(path, schema):
    path = Path(path).resolve()
    if any(p.lower().startswith(".env") for p in path.parts) or path.suffix.lower() != ".json":
        raise PipelineError("Research inputs must be JSON files and cannot be .env files")
    if path.stat().st_size > 2_000_000:
        raise PipelineError("Research input exceeds 2 MB limit")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise PipelineError("Research input is not valid UTF-8 JSON") from exc
    return validate(value, schema)
