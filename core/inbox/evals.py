"""Synthetic reply-classification contract evals; no mailbox/model access."""
from email.message import EmailMessage
import json

from core.orchestrator.config import ROOT
from core.inbox.parsing import normalize
from core.inbox.triage import classify


def evaluate():
    cases = json.loads((ROOT / "agents/reply_triage/evals/cases.json").read_text(encoding="utf-8"))["cases"]
    output = []
    for case in cases:
        message = EmailMessage()
        message["From"] = "hello@example.test"
        message["To"] = "operator@synthetic.test"
        message["Subject"] = case.get("subject", "A synthetic reply")
        for key, value in case.get("headers", {}).items():
            message[key] = value
        message.set_content(case["body"])
        actual, reason = classify(normalize(message.as_bytes()))
        output.append({"agent": "reply_triage", "case": case["name"], "expected": case["expected"],
                       "actual": actual, "passed": actual == case["expected"], "reason": reason})
    return output
