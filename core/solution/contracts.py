from core.research.contracts import validate as validate


TEXT = {"type": "string", "minLength": 1, "maxLength": 5000}
ID = {"type": "string", "pattern": "^[A-Za-z0-9_-]+$", "maxLength": 100}
REFERENCE = {"type": "object", "properties": {"kind": {"enum": ["evidence", "reply"]}, "id": ID,
    "quote": {"type": "string", "minLength": 5, "maxLength": 2000}}, "required": ["kind", "id", "quote"], "additionalProperties": False}
REFS = {"type": "array", "items": REFERENCE, "minItems": 1, "maxItems": 10}
SCOPE = {"type": "object", "properties": {"id": ID, "title": TEXT, "description": TEXT, "references": REFS},
         "required": ["id", "title", "description", "references"], "additionalProperties": False}
CRITERION = {"type": "object", "properties": {"id": ID, "scope_id": ID, "given": TEXT, "when": TEXT, "then": TEXT},
             "required": ["id", "scope_id", "given", "when", "then"], "additionalProperties": False}
QUESTION = {"type": "object", "properties": {"id": ID, "question": TEXT, "blocking": {"type": "boolean"},
    "answer": {"anyOf": [{"type": "null"}, {"type": "object", "properties": {"text": TEXT, "reference": REFERENCE},
                                            "required": ["text", "reference"], "additionalProperties": False}]}},
    "required": ["id", "question", "blocking", "answer"], "additionalProperties": False}
MILESTONE = {"type": "object", "properties": {"id": ID, "title": TEXT,
    "scope_ids": {"type": "array", "items": ID, "minItems": 1, "uniqueItems": True},
    "hours": {"type": "number", "minimum": .25, "maximum": 1000, "multipleOf": .25},
    "calendar_days": {"type": "integer", "minimum": 1, "maximum": 90}},
    "required": ["id", "title", "scope_ids", "hours", "calendar_days"], "additionalProperties": False}
ARCHITECTURE = {"type": "object", "properties": {
    "stack": {"type": "array", "items": TEXT, "maxItems": 10, "uniqueItems": True},
    "data_model": TEXT, "integrations": {"type": "array", "items": TEXT, "maxItems": 10},
    "hosting": TEXT, "auth": TEXT, "secret_requirements": {"type": "array", "items": TEXT, "maxItems": 10}},
    "required": ["stack", "data_model", "integrations", "hosting", "auth", "secret_requirements"], "additionalProperties": False}
SPEC = {"type": "object", "properties": {
    "lead_id": ID, "offer_id": ID, "decision": {"enum": ["draft", "reduce_scope", "decline"]},
    "decision_reasons": {"type": "array", "items": TEXT, "minItems": 1, "maxItems": 20},
    "problem": {"type": "object", "properties": {"text": TEXT, "references": REFS}, "required": ["text", "references"], "additionalProperties": False},
    "goals": {"type": "array", "items": TEXT, "minItems": 1, "maxItems": 20},
    "in_scope": {"type": "array", "items": SCOPE, "minItems": 1, "maxItems": 20},
    "out_of_scope": {"type": "array", "items": TEXT, "minItems": 1, "maxItems": 20},
    "assumptions": {"type": "array", "items": TEXT, "maxItems": 20},
    "client_questions": {"type": "array", "items": QUESTION, "maxItems": 30},
    "acceptance_criteria": {"type": "array", "items": CRITERION, "minItems": 1, "maxItems": 50},
    "architecture": ARCHITECTURE,
    "milestones": {"type": "array", "items": MILESTONE, "maxItems": 20},
    "quote": {"type": "object", "properties": {"currency": {"type": "string", "pattern": "^[A-Z]{3}$"},
        "amount_cents": {"type": ["integer", "null"], "minimum": 1, "maximum": 1000000000},
        "pricing_basis": TEXT, "change_request_terms": TEXT},
        "required": ["currency", "amount_cents", "pricing_basis", "change_request_terms"], "additionalProperties": False}},
    "required": ["lead_id", "offer_id", "decision", "decision_reasons", "problem", "goals", "in_scope", "out_of_scope",
                 "assumptions", "client_questions", "acceptance_criteria", "architecture", "milestones", "quote"], "additionalProperties": False}
