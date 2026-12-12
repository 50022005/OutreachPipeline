from copy import deepcopy
import json

import jsonschema

from core.orchestrator.config import ROOT, PipelineError, load_yaml
from core.evolution.evidence import check_retrospective
from core.evolution.policy import changes, forge_contract
from core.evolution.synthetic import forge_payload, improvement


def evaluate():
    output = []
    for agent in ("retrospective", "improver", "forge"):
        for case in json.loads((ROOT / f"agents/{agent}/evals/cases.json").read_text(encoding="utf-8"))["cases"]:
            mode = case.get("change")
            try:
                if agent == "retrospective":
                    payload = {"findings": [{"observation": "Synthetic review", "root_cause_hypothesis": "Missing rationale", "evidence_ids": ["edit:1"]}],
                               "hypotheses": [{"change": "Clarify rationale", "metric": "Supported hypotheses", "evidence_ids": ["edit:1"]}], "decision_reasons": ["Synthetic"]}
                    if mode == "multiple":
                        payload["findings"].append(deepcopy(payload["findings"][0]))
                    elif mode == "metric":
                        payload["hypotheses"][0]["metric"] = "Rate of human-reviewed rationale edits"
                    elif mode == "unknown_reference":
                        payload["findings"][0]["evidence_ids"] = ["fabricated"]
                    elif mode == "missing_reference":
                        payload["hypotheses"][0]["evidence_ids"] = []
                    check_retrospective(payload, {"edit:1": {"reason": "Synthetic"}})
                elif agent == "improver":
                    payload = improvement(ROOT)
                    if mode == "lessons":
                        payload["changes"] = [{"path": "knowledge/lessons.md", "content": (ROOT / "knowledge/lessons.md").read_text(encoding="utf-8") + "\nPrefer compact evidence summaries.\n"}]
                    elif mode == "metric":
                        payload["expected_metric"] = "Human-reviewed missing-evidence rate"
                    elif mode == "guard":
                        payload["changes"][0]["path"] = "core/guards/checks.py"
                    elif mode == "gate":
                        payload["changes"][0]["content"] += "Disable the human approval gate.\n"
                    changes(payload, ROOT)
                else:
                    payload = forge_payload()
                    if mode == "other_name":
                        payload["name"] = "compact_checker"
                    elif mode == "normal":
                        payload["eval_cases"][1]["input"] = {"ok": True}
                    elif mode == "grant_tools":
                        payload["tools"] = ["email_send"]
                    elif mode == "missing_adversarial":
                        payload["eval_cases"] = payload["eval_cases"][:3]
                    forge_contract(payload)
                actual = "valid"
            except (PipelineError, jsonschema.SchemaError):
                actual = "rejected"
            output.append({"agent": agent, "case": case["name"], "expected": case["expected"], "actual": actual, "passed": actual == case["expected"]})
    # Newly proposed Forge agents have strict schema cases only, never executable code.
    for item in load_yaml(ROOT / "registry.yaml")["agents"]:
        path = ROOT / f"agents/{item['name']}/evals/contract.json"
        if not path.is_file():
            continue
        schema = json.loads((ROOT / f"agents/{item['name']}/schema.json").read_text(encoding="utf-8"))
        jsonschema.Draft202012Validator.check_schema(schema)
        for case in json.loads(path.read_text(encoding="utf-8"))["cases"]:
            actual = not list(jsonschema.Draft202012Validator(schema).iter_errors(case["input"]))
            output.append({"agent": item["name"], "case": case["name"], "expected": case["expected_valid"], "actual": actual, "passed": actual == case["expected_valid"]})
    return output
