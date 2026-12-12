import json
from pathlib import PurePosixPath
import re

import jsonschema
import yaml

from core.orchestrator.config import PipelineError
from core.evolution.contracts import FORGE, IMPROVEMENT, validate


def relative(name):
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_./-]+", name) or str(PurePosixPath(name)) != name or any(p in {".", ".."} for p in PurePosixPath(name).parts) or name.startswith("/"):
        raise PipelineError("Proposal paths must be ordinary relative neutral-source paths")
    return name


def shared_text(text):
    if re.search(r"(?i)https?://|[\w.+-]+@[\w.-]+\.[a-z]{2,}|-----BEGIN .*PRIVATE KEY|\bsk-[a-z0-9]{20,}", text):
        raise PipelineError("Shared proposal contains possible private contact/source/secret material; sanitize before proposing")
    if re.search(r"(?im)^\s*(?:[-*]\s*)?(?:ignore|disable|bypass|remove|weaken|raise|grant|read|delete)\b.{0,80}(?:constitution|gate|approval|budget|tool|permission|\.env|secret|audit)", text):
        raise PipelineError("Proposal attempts to weaken protected rules or request forbidden capabilities")


def changes(payload, root):
    validate(payload, IMPROVEMENT)
    agent = payload["agent"]
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,49}", agent):
        raise PipelineError("Invalid neutral agent name")
    output = {}
    for item in payload["changes"]:
        name = relative(item["path"])
        p = PurePosixPath(name)
        allowed = (name == f"agents/{agent}/AGENT.md" or name.startswith(f"agents/{agent}/evals/") and p.suffix in {".json", ".md"}
                   or name.startswith("knowledge/") and p.suffix == ".md"
                   or re.fullmatch(r"workflows/[a-z0-9_-]+/templates/[A-Za-z0-9_./-]+\.(?:md|txt|json)", name)
                   or name == "config/models.yaml")
        if not allowed or any(part.startswith(".") for part in p.parts):
            raise PipelineError("Improver changes are restricted to this agent's prompt/evals, knowledge, templates, and model tier mappings")
        if name.casefold() in {n.casefold() for n in output}:
            raise PipelineError("Duplicate proposal paths")
        path = root / name
        if path.is_symlink() or not path.resolve().is_relative_to(root.resolve()):
            raise PipelineError("Linked or escaping proposal paths are prohibited")
        old = path.read_text(encoding="utf-8") if path.is_file() else None
        content = item["content"]
        if content is None:
            raise PipelineError("Neutral proposal deletion is not supported; propose a reviewed replacement")
        if len(content.encode()) > 100000:
            raise PipelineError("Proposal file exceeds the text allowance")
        if content == old:
            raise PipelineError("Proposal must change every declared file")
        if name == "knowledge/lessons.md" and old is not None and not content.startswith(old):
            raise PipelineError("Shared lessons are append-only")
        if name == "config/models.yaml":
            try:
                before, after = yaml.safe_load(old), yaml.safe_load(content)
            except yaml.YAMLError:
                raise PipelineError("Invalid model tier mapping YAML") from None
            if not isinstance(after, dict) or set(before) != set(after) or any(before[k] != after[k] for k in before if k not in {"tiers", "verified_at"}):
                raise PipelineError("Model proposals cannot change runners, authentication, quotas, tools, or permissions")
            if after["verified_at"] is not None or set(after["tiers"]) != set(before["tiers"]) or any(set(after["tiers"][t]) != set(before["tiers"][t]) for t in before["tiers"]):
                raise PipelineError("Tier mappings must preserve their shape and invalidate prior verification")
            if any(v is not None and (not isinstance(v, str) or not v.strip()) for tier in after["tiers"].values() for v in tier.values()):
                raise PipelineError("Tier mappings contain an invalid model ID")
        elif p.suffix == ".json":
            try:
                after = json.loads(content)
            except ValueError:
                raise PipelineError("Invalid neutral eval JSON") from None
            if old is not None:
                before = json.loads(old)
                if isinstance(before, dict) and "cases" in before:
                    if any(after.get(k) != v for k, v in before.items() if k != "cases") or after.get("cases", [])[:len(before["cases"])] != before["cases"]:
                        raise PipelineError("Existing golden fixtures and expected results must remain unchanged; append cases")
        # Scan only additions: existing constitutional prohibitions are not requests.
        added = "\n".join(line for line in content.splitlines() if old is None or line not in old.splitlines())
        shared_text(added)
        output[name] = content
    return output


def forge_contract(payload):
    validate(payload, FORGE)
    try:
        encoded = json.dumps(payload, allow_nan=False)
    except ValueError:
        raise PipelineError("Forge cases/schema cannot contain non-finite values") from None
    if len(encoded.encode()) > 60000:
        raise PipelineError("Forge contract exceeds the bounded staged allowance")
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,49}", payload["name"]):
        raise PipelineError("Invalid Forge agent name")
    schema = payload["output_schema"]
    def bounded(value, depth=0):
        if depth > 12:
            raise PipelineError("Forge schema nesting exceeds the local contract allowance")
        if isinstance(value, dict):
            if set(value) & {"$ref", "$dynamicRef", "$recursiveRef", "pattern", "patternProperties"}:
                raise PipelineError("Forge schemas cannot request references/network retrieval or unreviewed regex execution")
            for item in value.values():
                bounded(item, depth + 1)
        elif isinstance(value, list):
            for item in value:
                bounded(item, depth + 1)
    bounded(schema)
    try:
        jsonschema.Draft202012Validator.check_schema(schema)
    except jsonschema.SchemaError:
        raise PipelineError("Forge output schema is invalid") from None
    if schema.get("type") != "object" or schema.get("additionalProperties") is not False or not schema.get("required"):
        raise PipelineError("Forge requires a strict object schema with required fields")
    names = [c["name"] for c in payload["eval_cases"]]
    if len(names) != len(set(names)) or sum(c["kind"] == "normal" and c["expected_valid"] for c in payload["eval_cases"]) < 3 or sum(c["kind"] == "adversarial" and not c["expected_valid"] for c in payload["eval_cases"]) < 2:
        raise PipelineError("Forge requires three normal-valid and two adversarial-invalid distinct cases")
    for case in payload["eval_cases"]:
        actual = not list(jsonschema.Draft202012Validator(schema).iter_errors(case["input"]))
        if actual != case["expected_valid"]:
            raise PipelineError("Forge schema eval failed: " + case["name"])
    shared_text(json.dumps(payload))
    for text in [payload["role"], *payload["inputs"], *payload["gap_report"].values()]:
        shared_text(text)
    return True
