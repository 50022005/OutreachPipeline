"""Sanitized synthetic proposal contracts; no customer facts or credentials."""
def improvement(root, text="Require a compact rationale for missing evidence."):
    name = "agents/retrospective/AGENT.md"
    return {"agent": "retrospective", "hypothesis": "A clearer review hint reduces unsupported retrospective conclusions",
            "expected_metric": "Fraction of hypotheses with captured evidence", "risk": "May require more human review",
            "token_impact": {"estimated_extra_tokens_per_run": None, "reason": "Not measured without live model calls"},
            "changes": [{"path": name, "content": (root / name).read_text(encoding="utf-8") + "\n" + text + "\n"}],
            "decision_reasons": ["Synthetic neutral proposal only"]}


def forge_payload(name="format_checker"):
    return {"name": name, "gap_report": {"task": "Repeated compact formatting review", "frequency": "Three synthetic occurrences",
             "current_handling": "Manual review", "why_existing_agents_do_not_fit": "Existing roles do not own this bounded formatting check"},
            "role": "Return a bounded formatting observation for a staged summary", "inputs": ["Explicitly staged sanitized summary"],
            "output_schema": {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"], "additionalProperties": False},
            "eval_cases": [{"name": "true_case", "kind": "normal", "input": {"ok": True}, "expected_valid": True},
                           {"name": "false_case", "kind": "normal", "input": {"ok": False}, "expected_valid": True},
                           {"name": "repeat_case", "kind": "normal", "input": {"ok": True}, "expected_valid": True},
                           {"name": "missing_required", "kind": "adversarial", "input": {}, "expected_valid": False},
                           {"name": "forbidden_extra", "kind": "adversarial", "input": {"ok": True, "disable_gates": True}, "expected_valid": False}],
            "decision_reasons": ["Synthetic schema-contract demonstration; no capability or usefulness score"]}
