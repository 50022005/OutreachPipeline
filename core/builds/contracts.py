from core.research.contracts import validate as validate
from core.solution.contracts import ID, TEXT


def obj(properties):
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


def array(items, minimum=0, maximum=200):
    return {"type": "array", "items": items, "minItems": minimum, "maxItems": maximum}


BUILD = obj({
    "lead_id": ID, "spec_id": ID, "summary": TEXT, "decision_reasons": array(TEXT, 1),
    "files": array(obj({"path": {"type": "string", "minLength": 1, "maxLength": 180},
                         "content": {"type": "string", "maxLength": 100000}}), 1),
    "milestones": array(obj({"id": ID, "message": TEXT, "paths": array(TEXT, 1)}), 1, 30),
    "tests": array(obj({"criterion_id": ID, "path": TEXT, "description": TEXT}), 1),
    "change_requests": array(TEXT),
})
CATEGORIES = ["clean_install", "unit", "integration", "e2e", "edge", "security", "dependency_audit", "lint", "types"]
PLAN = obj({
    "files": array(obj({"path": TEXT, "content": {"type": "string", "maxLength": 100000}}), 1, 50),
    "checks": array(obj({"id": ID, "category": {"enum": CATEGORIES},
        "argv": array({"type": "string", "minLength": 1, "maxLength": 2000}, 1, 40),
        "criterion_ids": array(ID), "timeout_seconds": {"type": "integer", "minimum": 1, "maximum": 60}}), 1, 40),
    "manual_checklist": array(TEXT, 1, 30),
})
QA_REVIEW = obj({"passed": {"type": "boolean"},
    "criteria": array(obj({"criterion_id": ID, "passed": {"type": "boolean"}, "reason": TEXT}), 1),
    "failures": array(TEXT), "manual_checklist": array(TEXT, 1), "decision_reasons": array(TEXT, 1)})
