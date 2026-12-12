import re


SUPPRESSING = {"unsubscribe", "not_interested", "spam_complaint", "hard_bounce"}
IGNORED = {"out_of_office", "auto_reply"}
RESPONDABLE = {"interested", "question", "wrong_person"}
CLASSES = SUPPRESSING | IGNORED | RESPONDABLE | {"soft_bounce", "unknown"}


def classify(message):
    text = message["new_text"]
    lower = text.casefold()
    headers = message["headers"]
    reports = message["reports"]
    if reports:
        if any(r["complaint"] for r in reports):
            return "spam_complaint", "Structured abuse feedback report"
        if any(r["action"] == "failed" and r["status"].startswith("5.") for r in reports):
            return "hard_bounce", "Structured permanent delivery failure"
        if any(r["action"] == "delayed" or r["status"].startswith("4.") for r in reports):
            return "soft_bounce", "Structured temporary delivery failure; pause for review"
        return "unknown", "Delivery report could not be classified safely"
    automatic = headers.get("Auto-Submitted", "").casefold()
    # An explicit directive is still honored if the sender's mail client added
    # an automatic-response header. Quoted text has already been removed.
    if re.search(r"^\s*(?:please\s+)?(?:unsubscribe[.!]?|remove me(?: from .*)?|stop (?:emailing|contacting|messaging)(?: me)?[.!]?)\s*$", text, re.I):
        return "unsubscribe", "Explicit stop directive in new message text"
    if re.search(r"\b(?:this is spam|spam complaint|report(?:ing)? (?:this|you) as spam|stop spamming)\b", lower):
        return "spam_complaint", "Explicit complaint in new message text"
    if re.search(r"\bunsubscrib(?:e|ing)\b|\b(?:remove|take) (?:me|us)\b|\bopt (?:me |us )?out\b|"
                 r"\bno more (?:emails|e-mails|messages)\b|\b(?:stop|cease) (?:emailing|contacting|messaging|sending (?:me |us )?(?:emails|e-mails|messages))\b|"
                 r"\b(?:do not|don't|dont) (?:email|contact|message|send (?:me |us )?(?:any )?(?:more )?(?:emails|e-mails|messages))\b|^\s*(?:please )?stop[.!]?\s*$", lower):
        return "unsubscribe", "Explicit stop request in new message text"
    if re.search(r"\bnot interested\b|\bno thank(?:s| you)\b", lower):
        return "not_interested", "Explicit decline in new message text"
    if automatic and automatic != "no" or headers.get("X-Autoreply") or headers.get("X-Autorespond"):
        is_ooo = re.search(r"out of (?:the )?office|on vacation|annual leave", message["subject"] + " " + text, re.I)
        return ("out_of_office" if is_ooo else "auto_reply"), "Automatic response; not a real reply"
    if headers.get("List-Id") or headers.get("Precedence", "").lower() in {"bulk", "list", "junk"}:
        return "auto_reply", "List/bulk message; not a conversational response"
    if re.search(r"\bwrong person\b|\bnot (?:the right|your) (?:person|contact)\b|\bdon't handle this\b", lower):
        return "wrong_person", "Known contact says they are not the right person"
    if re.match(r"^\s*I(?:'m| am) (?:currently )?(?:out of (?:the )?office|on vacation|on annual leave)\b", text, re.I) and "?" not in text and "please send" not in lower:
        return "out_of_office", "Explicit absence notice; not a real reply"
    if re.search(r"^\s*(?:yes[,!\s]+please|sounds good|please send|send (?:me|us) (?:a|the) (?:quick )?(?:mockup|prototype)|i(?:'m| am) interested)\b", text, re.I):
        return "interested", "Explicit positive next-step response"
    if "?" in text:
        return "question", "Question in new message text; human must review the answer"
    return "unknown", "Ambiguous reply; needs human or approved-model triage"
