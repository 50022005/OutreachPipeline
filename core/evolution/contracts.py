from core.research.contracts import validate as validate
from core.builds.contracts import array, obj
from core.solution.contracts import ID, TEXT

CHANGE = obj({"path": TEXT, "content": {"type": ["string", "null"], "maxLength": 100000}})
IMPROVEMENT = obj({"agent": ID, "hypothesis": TEXT, "expected_metric": TEXT, "risk": TEXT,
    "token_impact": obj({"estimated_extra_tokens_per_run": {"type": ["integer", "null"], "minimum": 0}, "reason": TEXT}),
    "changes": array(CHANGE, 1, 30), "decision_reasons": array(TEXT, 1)})
RETROSPECTIVE = obj({"findings": array(obj({"observation": TEXT, "root_cause_hypothesis": TEXT, "evidence_ids": array(TEXT, 1)}), 1, 30),
    "hypotheses": array(obj({"change": TEXT, "metric": TEXT, "evidence_ids": array(TEXT, 1)}), 1, 30),
    "decision_reasons": array(TEXT, 1)})
FORGE = obj({"name": ID, "gap_report": obj({"task": TEXT, "frequency": TEXT, "current_handling": TEXT,
    "why_existing_agents_do_not_fit": TEXT}), "role": TEXT, "inputs": array(TEXT, 1),
    "output_schema": {"type": "object"}, "eval_cases": array(obj({"name": ID, "kind": {"enum": ["normal", "adversarial"]},
        "input": {}, "expected_valid": {"type": "boolean"}}), 5, 30), "decision_reasons": array(TEXT, 1)})
