"""Gated, one-use handoffs to the current chat's Gmail connector.

No credentials, SMTP client, hidden chat API, or network calls live here.
The trusted chat supplies account identity and independently read Gmail proof.
"""
from datetime import datetime, timedelta, timezone
from email.header import decode_header, make_header
from email.utils import getaddresses
import json
import re
import uuid

from core.orchestrator.config import PipelineError
from core.orchestrator.database import transaction
from core.orchestrator.workflow import _record_send, approval_fingerprint, audit, entity, sendable
from core.outreach.delivery import check_confirmation, export, utc
from core.outreach.drafts import current_settings


def record(db, ident):
    row = db.execute("SELECT * FROM gmail_sends WHERE id=?", (ident,)).fetchone()
    if not row:
        raise PipelineError("Unknown Gmail send record")
    return row


def account_address(account):
    if not isinstance(account, str) or not re.fullmatch(r"[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+", account):
        raise PipelineError("Supply the connected Gmail account email returned by get_profile")
    return account.casefold()


def payload_for(db, email_id, account, *, attempt=None):
    email, lead = sendable(db, email_id, _gmail_attempt=attempt)
    settings = current_settings(db)
    if account != account_address(settings.get("contact_email")):
        raise PipelineError("Connected Gmail account must match the approved sender contact_email")
    payload = {"to": lead["contact_email"], "from_address": account, "reply_to": account,
               "subject": email["subject"], "payload": {"mime_type": "text/plain", "charset": "utf-8",
                                                         "body": {"content": email["body"]}}}
    return email, payload


def prepare(db, home, email_id, account, *, dry_run=False, now=None):
    now = utc(now)
    account = account_address(account)
    email, payload = payload_for(db, email_id, account)
    # Existing export service supplies the same durable cap reservation and checks.
    export(db, current_settings(db), home, email_ids=[email_id], dry_run=dry_run, now=now)
    if dry_run:
        return {"dry_run": True, "email_id": email_id, "would_prepare": True, "sent": False}
    with transaction(db):
        email, payload = payload_for(db, email_id, account)
        fingerprint = approval_fingerprint(db, "email", email)
        previous = db.execute("SELECT * FROM gmail_sends WHERE email_id=? AND status!='cancelled'", (email_id,)).fetchone()
        if previous:
            if previous["status"] != "prepared":
                raise PipelineError("Gmail send already attempted; reconcile it, never automatically retry")
            if previous["fingerprint"] == fingerprint and previous["account"] == account:
                return view(previous)
            db.execute("UPDATE gmail_sends SET status='cancelled' WHERE id=?", (previous["id"],))
            audit(db, "gmail_preparation_superseded", previous["id"], {})
        ident = "gmail-" + uuid.uuid4().hex
        db.execute("INSERT INTO gmail_sends(id,email_id,revision,fingerprint,account,payload,status,created_at) VALUES(?,?,?,?,?,?,'prepared',?)",
                   (ident, email_id, email["revision"], fingerprint, account, json.dumps(payload, sort_keys=True), now.isoformat()))
        audit(db, "gmail_prepared", ident, {"email_id": email_id, "account": account})
        return view(record(db, ident))


def view(row):
    return {"id": row["id"], "email_id": row["email_id"], "status": row["status"],
            "account": row["account"], "message_id": row["message_id"], "thread_id": row["thread_id"],
            "finalized": bool(row["finalized"]), "reconciliation_error": row["reconciliation_error"],
            "approval_recorded": False, "sent": row["status"] == "sent"}


def begin(db, ident, account, *, allow_external=False, dry_run=False, now=None):
    now = utc(now)
    if not allow_external:
        raise PipelineError("Gmail dispatch needs the user's selected-email send instruction and --allow-external")
    account = account_address(account)
    if dry_run:
        return {"dry_run": True, "would_dispatch": False, "sent": False}
    with transaction(db):
        row = record(db, ident)
        if row["status"] != "prepared":
            raise PipelineError("Gmail dispatch is one-use; inspect/reconcile an existing attempt, never retry it")
        if row["account"] != account:
            raise PipelineError("Connected Gmail account changed")
        email, payload = payload_for(db, row["email_id"], account)
        if (row["revision"] != email["revision"] or row["fingerprint"] != approval_fingerprint(db, "email", email)
                or json.loads(row["payload"]) != payload):
            raise PipelineError("Gmail preparation is stale; review the current email and prepare it again")
        lead = entity(db, "lead", email["lead_id"])
        reservation = db.execute("SELECT reserved_day FROM export_items WHERE email_id=? AND revision=? AND status='pending'", (email["id"], email["revision"])).fetchone()
        if not reservation or reservation["reserved_day"] != now.date().isoformat():
            raise PipelineError("Prepare the email again today to renew its daily reservation")
        check_confirmation(db, email, lead, now, "User-approved Gmail connector handoff")
        db.execute("UPDATE gmail_sends SET status='dispatching',started_at=? WHERE id=?", (now.isoformat(), ident))
        audit(db, "gmail_dispatch_claimed", ident, {"email_id": email["id"]})
        return {**view(record(db, ident)), "connector_tool": "Gmail.send_email", "arguments": payload,
                "use_before": (now + timedelta(minutes=5)).isoformat(),
                "instructions": "Call the connected Gmail send_email exactly once with these arguments immediately. Never retry after timeout/error. Save its result with gmail reported, read that exact message ID using Gmail.read_email, then record that independent read with gmail complete. No SMTP. No implicit quoting or threading."}


def reported(db, ident, result, *, dry_run=False):
    row = record(db, ident)
    if row["status"] not in {"dispatching", "uncertain"}:
        raise PipelineError("Only an in-flight Gmail call can report a result")
    message_id = result.get("id") if isinstance(result, dict) else None
    if not isinstance(message_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{6,200}", message_id):
        raise PipelineError("Capture the actual Gmail send_email result with its message id")
    thread_id = result.get("thread_id")
    if thread_id is not None and (not isinstance(thread_id, str) or len(thread_id) > 200):
        raise PipelineError("Invalid Gmail thread id")
    if row["message_id"] and row["message_id"] != message_id:
        raise PipelineError("A different Gmail result is already bound to this attempt")
    if not dry_run:
        with transaction(db):
            db.execute("UPDATE gmail_sends SET message_id=?,thread_id=? WHERE id=? AND status IN ('dispatching','uncertain')", (message_id, thread_id, ident))
            audit(db, "gmail_connector_result_captured", ident, {"message_id": message_id})
    return {**view(record(db, ident)), "dry_run": dry_run, "receipt_still_required": True}


def uncertain(db, ident, *, dry_run=False):
    row = record(db, ident)
    if row["status"] not in {"dispatching", "uncertain"}:
        raise PipelineError("Only an in-flight attempt can have uncertain delivery")
    if not dry_run:
        with transaction(db):
            db.execute("UPDATE gmail_sends SET status='uncertain' WHERE id=? AND status='dispatching'", (ident,))
            audit(db, "gmail_delivery_unknown", ident, {"retry_allowed": False})
    return {**view(record(db, ident)), "dry_run": dry_run, "retry_allowed": False}


def verify_proof(row, proof, now):
    if not isinstance(proof, dict) or len(json.dumps(proof).encode()) > 100000:
        raise PipelineError("Supply one bounded Gmail read_email result, not a model summary")
    ident = proof.get("id")
    if not isinstance(ident, str) or not re.fullmatch(r"[A-Za-z0-9_-]{6,200}", ident):
        raise PipelineError("Gmail message ID missing or invalid")
    if not row["message_id"] or row["message_id"] != ident:
        raise PipelineError("Read the exact message id captured by gmail reported")
    labels = proof.get("label_ids")
    if not isinstance(labels, list) or "SENT" not in labels or "DRAFT" in labels:
        raise PipelineError("Gmail receipt must independently confirm SENT, not an unsent draft")
    mime = proof.get("payload", {})
    if not isinstance(mime, dict) or mime.get("mime_type") != "text/plain" or mime.get("parts") or mime.get("filename"):
        raise PipelineError("Gmail message must contain only the approved plain-text content")
    headers = {}
    values = mime.get("headers")
    if not isinstance(values, list) or len(values) > 100:
        raise PipelineError("Gmail proof needs bounded message headers")
    for header in values:
        if not isinstance(header, dict) or not isinstance(header.get("name"), str) or not isinstance(header.get("value"), str):
            raise PipelineError("Invalid Gmail message header")
        key = header["name"].casefold()
        if key not in {"from", "to", "subject", "cc", "bcc", "message-id", "reply-to"}:
            continue  # Delivery metadata such as Received may legitimately repeat.
        if key in headers:
            raise PipelineError("Ambiguous duplicate Gmail message headers")
        try:
            headers[key] = str(make_header(decode_header(header["value"])))
        except (LookupError, UnicodeError, ValueError):
            raise PipelineError("Invalid Gmail header encoding") from None
    payload = json.loads(row["payload"])
    for key, expected in (("from", row["account"]), ("to", payload["to"])):
        addresses = [address.casefold() for _, address in getaddresses([headers.get(key, "")])]
        if addresses != [expected.casefold()]:
            raise PipelineError("Gmail sender or recipient differs from the approved send")
    if headers.get("cc", "").strip() or headers.get("bcc", "").strip():
        raise PipelineError("Gmail proof contains unapproved additional recipients")
    if "reply-to" in headers and [a.casefold() for _, a in getaddresses([headers["reply-to"]])] != [row["account"]]:
        raise PipelineError("Gmail proof contains an unapproved Reply-To address")
    body = mime.get("body")
    content = body.get("content") if isinstance(body, dict) else None
    if (headers.get("subject") != payload["subject"] or not isinstance(content, str)
            or content.replace("\r\n", "\n").rstrip("\n") != payload["payload"]["body"]["content"].rstrip("\n")):
        raise PipelineError("Gmail message differs from the exact approved subject/body")
    try:
        sent_at = datetime.fromtimestamp(int(proof["internal_date"]) / 1000, timezone.utc)
    except (KeyError, TypeError, ValueError, OSError, OverflowError):
        raise PipelineError("Gmail proof needs a valid internal_date timestamp") from None
    if sent_at < datetime.fromisoformat(row["started_at"]) - timedelta(minutes=1) or sent_at > now + timedelta(minutes=1):
        raise PipelineError("Gmail receipt predates this dispatch or is in the future")
    rfc_id = headers.get("message-id")
    if proof.get("thread_id") is not None and (not isinstance(proof["thread_id"], str) or len(proof["thread_id"]) > 200):
        raise PipelineError("Invalid Gmail proof thread id")
    if row["thread_id"] and proof.get("thread_id") != row["thread_id"]:
        raise PipelineError("Gmail read result must match the captured thread id")
    if rfc_id:
        from core.inbox.parsing import message_id
        message_id(rfc_id)
    return ident, proof.get("thread_id"), sent_at, rfc_id


def complete(db, ident, proof, *, dry_run=False, now=None):
    now = utc(now)
    row = record(db, ident)
    if row["status"] not in {"dispatching", "uncertain", "sent"}:
        raise PipelineError("Claim the one-use dispatch before recording Gmail delivery")
    message_id, thread_id, sent_at, rfc_id = verify_proof(row, proof, now)
    if row["status"] == "sent":
        if row["message_id"] != message_id:
            raise PipelineError("A different Gmail receipt is already recorded")
        return {**view(row), "unchanged": True}
    if dry_run:
        return {"dry_run": True, "would_record_receipt": True, "sent": False}
    with transaction(db):
        row = record(db, ident)
        if row["status"] not in {"dispatching", "uncertain"}:
            raise PipelineError("Gmail attempt changed; inspect the existing receipt")
        if db.execute("SELECT 1 FROM gmail_sends WHERE account=? AND message_id=? AND id!=?", (row["account"], message_id, ident)).fetchone():
            raise PipelineError("Gmail message ID was already used for another send")
        finalized, error = True, None
        db.execute("SAVEPOINT gmail_state_update")
        try:
            _record_send(db, row["email_id"], sent_at, "Verified Gmail connector SENT receipt", rfc_id, gmail_attempt=ident)
        except PipelineError as exc:
            db.execute("ROLLBACK TO gmail_state_update")
            finalized, error = False, str(exc)
        finally:
            db.execute("RELEASE gmail_state_update")
        db.execute("UPDATE gmail_sends SET status='sent',message_id=?,thread_id=?,sent_at=?,proof=?,finalized=?,reconciliation_error=? WHERE id=?",
                   (message_id, thread_id, sent_at.isoformat(), json.dumps(proof, sort_keys=True), int(finalized), error, ident))
        if not finalized:
            db.execute("UPDATE export_items SET status='confirmed' WHERE email_id=? AND revision=? AND status='pending'", (row["email_id"], row["revision"]))
        audit(db, "gmail_receipt_verified", ident, {"email_id": row["email_id"], "message_id": message_id, "finalized": finalized, "policy_exception": error})
        return view(record(db, ident))
