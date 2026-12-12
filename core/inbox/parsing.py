from email import policy
from email.parser import BytesParser
from email.utils import getaddresses
import hashlib
from html.parser import HTMLParser
import json
import re

from core.orchestrator.config import PipelineError


MAX_MESSAGE_BYTES = 2_000_000
MAX_TEXT = 100_000
MESSAGE_ID = re.compile(r"<[^<>\s@]+@[^<>\s@]+>")


def message_id(value):
    if not isinstance(value, str) or not MESSAGE_ID.fullmatch(value) or len(value) > 250:
        raise PipelineError("Use an RFC Message-ID in angle brackets, without whitespace")
    return value


def ids(value):
    return list(dict.fromkeys(MESSAGE_ID.findall(value or "")))[:30]


def safe_text(value):
    return "".join(c for c in str(value).replace("\r\n", "\n").replace("\r", "\n") if ord(c) >= 32 or c in "\n\t")


class HTMLText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []
        self.parts = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        hidden = (any(h for _, h in self.stack) or tag in {"script", "style", "blockquote", "noscript", "template"}
                  or any(name in attrs.get("class", "").lower() for name in ("gmail_quote", "yahoo_quoted", "moz-cite-prefix")))
        if not hidden and tag in {"p", "div", "br", "li", "tr"}:
            self.parts.append("\n")
        if tag not in {"br", "img", "meta", "link", "hr", "input", "wbr", "source", "area", "base", "embed", "param", "track", "col"}:
            self.stack.append((tag, hidden))

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] == tag:
                del self.stack[index:]
                break
        if tag in {"p", "div", "li", "tr"} and not any(h for _, h in self.stack):
            self.parts.append("\n")

    def handle_data(self, data):
        if not any(h for _, h in self.stack):
            self.parts.append(data)


def new_text(text):
    lines = []
    for line in safe_text(text).splitlines():
        stripped = line.strip()
        if (re.match(r"^On .{0,400}wrote:\s*$", stripped, re.I)
                or re.match(r"^-{2,}\s*(Original Message|Forwarded message)\s*-*", stripped, re.I)
                or stripped == "--"):
            break
        if not stripped.startswith(">"):
            lines.append(line)
    return "\n".join(lines).strip()[:MAX_TEXT]


def _payload_text(part):
    raw = part.get_payload(decode=True)
    if raw is None:
        return ""
    try:
        return raw.decode(part.get_content_charset() or "utf-8", "replace")
    except LookupError:
        return raw.decode("utf-8", "replace")


def _report_recipient(value):
    return str(value or "").split(";", 1)[-1].strip().strip("<>").strip().casefold()


def normalize(raw):
    if not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_MESSAGE_BYTES:
        raise PipelineError("Inbox messages must contain 1 byte to 2 MB of RFC822 data")
    try:
        msg = BytesParser(policy=policy.default).parsebytes(raw)
        for number, part in enumerate(msg.walk()):
            if number >= 100:
                raise PipelineError("Inbox message exceeds MIME part limit")
    except RecursionError:
        raise PipelineError("Inbox MIME nesting exceeds safe parsing depth") from None
    senders = [address.casefold() for _, address in getaddresses(msg.get_all("from", [])) if address]
    recipients = [address.casefold() for _, address in getaddresses(msg.get_all("to", []) + msg.get_all("cc", [])) if address]
    plain_parts, html_parts, reports = [], [], []
    report_type = msg.get_param("report-type") if msg.get_content_type() == "multipart/report" else None
    # Reports are direct children of the outer report. Returned/forwarded
    # message attachments must never supply a new delivery failure event.
    for part in msg.iter_parts() if msg.is_multipart() else []:
        if report_type == "delivery-status" and part.get_content_type() == "message/delivery-status":
            for block in part.get_payload() if isinstance(part.get_payload(), list) else []:
                recipient = _report_recipient(block.get("Final-Recipient") or block.get("Original-Recipient"))
                if recipient:
                    reports.append({"recipient": recipient, "action": str(block.get("Action", "")).lower(),
                                    "status": str(block.get("Status", "")), "complaint": False})
        if report_type == "feedback-report" and part.get_content_type() == "message/feedback-report":
            payload = part.get_payload()
            if isinstance(payload, list):
                block = payload[0] if payload else None
            else:
                block = BytesParser(policy=policy.default).parsebytes(_payload_text(part).encode())
            if block:
                recipient = _report_recipient(block.get("Original-Rcpt-To"))
                if recipient and str(block.get("Feedback-Type", "")).lower() == "abuse":
                    reports.append({"recipient": recipient, "action": "failed", "status": "", "complaint": True})
    def collect(part):
        if part.get_content_disposition() == "attachment" or part.get_content_type() in {"message/rfc822", "message/delivery-status", "message/feedback-report"}:
            return
        if part.is_multipart():
            for child in part.iter_parts():
                collect(child)
        elif part.get_content_type() == "text/plain":
            plain_parts.append(_payload_text(part))
        elif part.get_content_type() == "text/html":
            parser = HTMLText()
            parser.feed(_payload_text(part))
            html_parts.append("".join(parser.parts))
    collect(msg)
    # Embedded forwarded messages are not used as current-message sender identity.
    text = safe_text("\n".join(plain_parts or html_parts))[:MAX_TEXT]
    external = ids(str(msg.get("Message-ID", "")))
    subject = " ".join(safe_text(msg.get("Subject", "")).split())[:300]
    headers = {key: " ".join(safe_text(msg.get(key, "")).split())[:1000] for key in (
        "Auto-Submitted", "X-Autoreply", "X-Autorespond", "Precedence", "List-Id", "Authentication-Results")}
    value = {"message_id": external[0] if len(external) == 1 else None, "from": senders, "to": recipients,
             "subject": subject, "body": text, "new_text": new_text(text), "references": ids(" ".join(msg.get_all("References", []))),
             "in_reply_to": ids(" ".join(msg.get_all("In-Reply-To", []))), "headers": headers, "reports": reports,
             "duplicate_from_header": len(msg.get_all("From", [])) != 1}
    value["content_hash"] = hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()
    value["raw_hash"] = hashlib.sha256(raw).hexdigest()
    return value
