from datetime import datetime, timedelta, timezone
import csv
import hashlib
import io
import json

from core.orchestrator.config import PipelineError, private_file
from core.orchestrator.database import transaction
from core.orchestrator.workflow import approval_fingerprint, audit, entity, is_suppressed, sendable
from core.outreach.contracts import policy, plain
from core.outreach.drafts import current_settings, validate_stored


def utc(now=None):
    value = now or datetime.now(timezone.utc)
    if value.tzinfo is None:
        raise PipelineError("Delivery time must include a timezone")
    return value.astimezone(timezone.utc)


def active_sequence(db, lead):
    if is_suppressed(db, lead):
        raise PipelineError("Recipient is suppressed")
    if db.execute("SELECT 1 FROM replies WHERE lead_id=? AND (classification IS NULL OR classification NOT IN ('out_of_office','auto_reply')) LIMIT 1", (lead["id"],)).fetchone():
        raise PipelineError("A reply is awaiting handling; follow-ups are paused")
    states = {"sent": 1, "followup_1": 2, "followup_2": 3}
    if lead["status"] not in states:
        raise PipelineError("Lead is not awaiting a follow-up")
    return states[lead["status"]]


def due_at(db, email, settings):
    lead = entity(db, "lead", email["lead_id"])
    if email["kind"] == "reply":
        from core.inbox.responses import context
        mapping = db.execute("SELECT reply_id FROM reply_drafts WHERE email_id=?", (email["id"],)).fetchone()
        if not mapping:
            raise PipelineError("Reply lacks a captured source message")
        context(db, mapping["reply_id"])
        return None
    if email["kind"] == "initial":
        if lead["status"] != "email_approved":
            raise PipelineError("Initial email is not at the approved send stage")
        return None
    expected = active_sequence(db, lead)
    if email["sequence"] != expected or expected > policy(settings)["max_followups"]:
        raise PipelineError("Follow-ups must be sent in order within the configured cap")
    previous = db.execute("SELECT sent_at FROM emails WHERE lead_id=? AND sequence=? AND status='sent' AND kind IN ('initial','followup')", (lead["id"], expected - 1)).fetchone()
    if not previous or not previous["sent_at"]:
        raise PipelineError("Previous message has not been confirmed sent")
    return datetime.fromisoformat(previous["sent_at"]) + timedelta(days=policy(settings)["followup_spacing_days"])


def schedule(db, settings, *, lead_id=None, dry_run=False):
    policy(settings)
    rows = db.execute("SELECT * FROM emails WHERE kind='followup' AND status!='sent'" + (" AND lead_id=?" if lead_id else "") + " ORDER BY lead_id,sequence", (lead_id,) if lead_id else ()).fetchall()
    output = []
    context = __import__("contextlib").nullcontext() if dry_run or db.in_transaction else transaction(db)
    with context:
        for email in rows:
            try:
                due = due_at(db, email, settings)
            except PipelineError as exc:
                output.append({"id": email["id"], "scheduled_at": None, "paused_reason": str(exc)})
                if not dry_run:
                    db.execute("UPDATE emails SET scheduled_at=NULL WHERE id=?", (email["id"],))
                continue
            output.append({"id": email["id"], "scheduled_at": due.isoformat(), "approval_required": True})
            if not dry_run and email["scheduled_at"] != due.isoformat():
                db.execute("UPDATE emails SET scheduled_at=? WHERE id=?", (due.isoformat(), email["id"]))
                audit(db, "followup_scheduled", email["id"], {"scheduled_at": due.isoformat()})
    return {"dry_run": dry_run, "followups": output}


def available_slots(db, settings, now, *, exclude_email=None):
    day = now.date().isoformat()
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + timedelta(days=1)
    sent = db.execute("SELECT COUNT(*) FROM emails WHERE kind='initial' AND sent_at>=? AND sent_at<?", (start.isoformat(), end.isoformat())).fetchone()[0]
    reserved = db.execute("SELECT COUNT(*) FROM export_items i JOIN emails e ON e.id=i.email_id WHERE i.status='pending' "
                          "AND i.reserved_day=? AND e.kind='initial' AND e.status!='sent' AND (? IS NULL OR e.id!=?)",
                          (day, exclude_email, exclude_email)).fetchone()[0]
    extra = 0
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='gmail_sends'").fetchone():
        extra = db.execute("SELECT COUNT(*) FROM gmail_sends g JOIN emails e ON e.id=g.email_id WHERE e.kind='initial' "
                           "AND (? IS NULL OR e.id!=?) AND ((g.status IN ('dispatching','uncertain') AND NOT EXISTS "
                           "(SELECT 1 FROM export_items x WHERE x.email_id=e.id AND x.status='pending' AND x.reserved_day=?)) "
                           "OR (g.status='sent' AND g.finalized=0 AND g.sent_at>=? AND g.sent_at<?))",
                           (exclude_email, exclude_email, day, start.isoformat(), end.isoformat())).fetchone()[0]
    return policy(settings)["max_new_per_day"] - sent - reserved - extra


def csv_bytes(rows):
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\r\n")
    threaded = any(row.get("in_reply_to") or row.get("references") for row in rows)
    writer.writerow(["email_id", "to", "subject", "body"] + (["in_reply_to", "references"] if threaded else []))
    for row in rows:
        values = [row["id"], row["to"], row["subject"], row["body"]] + ([row.get("in_reply_to", ""), row.get("references", "")] if threaded else [])
        if any(str(value).lstrip().startswith(("=", "+", "-", "@")) for value in values):
            raise PipelineError("CSV cell starts with a spreadsheet formula; revise it before export")
        writer.writerow(values)
    return stream.getvalue().encode("utf-8")


def thread_fields(db, email):
    if email["kind"] != "reply":
        return {}
    from core.inbox.responses import context
    row = db.execute("SELECT reply_id FROM reply_drafts WHERE email_id=?", (email["id"],)).fetchone()
    if not row:
        raise PipelineError("Reply is not associated with a captured message")
    _, _, message = context(db, row["reply_id"])
    ident = message["message_id"] or ""
    refs = list(dict.fromkeys(message["references"] + ([ident] if ident else [])))[-20:]
    return {"in_reply_to": ident, "references": " ".join(refs)}


def _restore_batch(db, ident, home, now):
    batch = db.execute("SELECT * FROM export_batches WHERE id=?", (ident,)).fetchone()
    if not batch:
        raise PipelineError("Unknown export batch")
    rows = []
    refresh = []
    for item in db.execute("SELECT * FROM export_items WHERE batch_id=? ORDER BY email_id", (ident,)).fetchall():
        email, lead = sendable(db, item["email_id"])
        validate_stored(db, email["id"])
        due = due_at(db, email, current_settings(db))
        if due and due > now:
            raise PipelineError("Follow-up is not due yet")
        if item["status"] != "pending" or email["revision"] != item["revision"] or approval_fingerprint(db, "email", email) != item["fingerprint"]:
            raise PipelineError("Export is stale or already confirmed; do not reuse its CSV")
        if email["kind"] == "initial" and item["reserved_day"] != now.date().isoformat():
            refresh.append(email["id"])
        rows.append({"id": email["id"], "to": lead["contact_email"], "subject": email["subject"], "body": email["body"], **thread_fields(db, email)})
    if refresh:
        if len(refresh) > available_slots(db, current_settings(db), now):
            raise PipelineError("Daily export/send cap reached; old batch cannot be reissued today")
        for email_id in refresh:
            db.execute("UPDATE export_items SET reserved_day=? WHERE batch_id=? AND email_id=? AND status='pending'",
                       (now.date().isoformat(), ident, email_id))
        audit(db, "manual_export_reissued", ident, {"email_ids": refresh, "reserved_day": now.date().isoformat()})
    data = csv_bytes(rows)
    if hashlib.sha256(data).hexdigest() != batch["content_hash"]:
        raise PipelineError("Export contents no longer match the approved batch")
    path = private_file(home, batch["path"])
    if path.is_file():
        if path.read_bytes() != data:
            raise PipelineError("Existing CSV was modified; preserve it for review and use a new private state path")
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as output:
            output.write(data)
    return {"batch_id": ident, "path": str(path), "emails": len(rows), "sent": False}


def restore_batch(db, ident, home, *, now=None):
    with transaction(db):
        return _restore_batch(db, ident, home, utc(now))


def export(db, settings, home, *, email_ids=None, dry_run=False, now=None):
    now = utc(now)
    policy(settings)
    requested = list(dict.fromkeys(email_ids or []))
    if len(requested) > 100:
        raise PipelineError("Export accepts at most 100 selected emails")
    if requested:
        rows = [entity(db, "email", ident) for ident in requested]
    else:
        rows = db.execute("SELECT e.* FROM emails e JOIN email_drafts d ON d.email_id=e.id "
                          "WHERE e.status='approved' AND NOT EXISTS (SELECT 1 FROM export_items i WHERE i.email_id=e.id AND i.revision=e.revision AND i.status='pending') ORDER BY e.id").fetchall()
    context = __import__("contextlib").nullcontext() if dry_run else transaction(db)
    selected, skipped, existing_batches = [], [], set()
    with context:
        slots = available_slots(db, settings, now)
        for item in sorted(rows, key=lambda r: r["id"]):
            try:
                email, lead = sendable(db, item["id"])
                validate_stored(db, email["id"], settings)
                due = due_at(db, email, settings)
                if due is not None and due > now:
                    raise PipelineError("Follow-up is not due yet")
                reservation = db.execute("SELECT * FROM export_items WHERE email_id=? AND revision=? AND status='pending'", (email["id"], email["revision"])).fetchone()
                if reservation:
                    if reservation["status"] != "pending":
                        raise PipelineError("This revision's export is no longer pending")
                    existing_batches.add(reservation["batch_id"])
                    continue
                if email["kind"] == "initial":
                    if slots <= 0:
                        raise PipelineError("Daily export/send cap reached")
                    slots -= 1
                selected.append({"id": email["id"], "revision": email["revision"], "to": lead["contact_email"],
                                 "subject": email["subject"], "body": email["body"], "fingerprint": approval_fingerprint(db, "email", email),
                                 **thread_fields(db, email),
                                 "approval_id": db.execute("SELECT id FROM approvals WHERE gate=? AND entity_id=? ORDER BY id DESC LIMIT 1", ("G3" if email["kind"] == "reply" else "G2", email["id"])).fetchone()[0]})
            except PipelineError as exc:
                if requested:
                    raise
                skipped.append({"id": item["id"], "reason": str(exc)})
        if selected and existing_batches:
            raise PipelineError("Select previously exported messages separately from new messages")
        if existing_batches:
            if len(existing_batches) != 1:
                raise PipelineError("Select messages from one existing export batch")
            batch_id = next(iter(existing_batches))
        elif selected:
            data = csv_bytes(selected)
            batch_id = "export-" + hashlib.sha256(json.dumps([(r["id"], r["revision"], r["fingerprint"], r["approval_id"]) for r in selected]).encode()).hexdigest()[:24]
            if not dry_run:
                relative = f"exports/{batch_id}.csv"
                db.execute("INSERT INTO export_batches(id,path,content_hash,created_at) VALUES(?,?,?,?)",
                           (batch_id, relative, hashlib.sha256(data).hexdigest(), now.isoformat()))
                for row in selected:
                    db.execute("INSERT INTO export_items(email_id,revision,batch_id,fingerprint,reserved_day,status) VALUES(?,?,?,?,?,'pending')",
                               (row["id"], row["revision"], batch_id, row["fingerprint"], now.date().isoformat()))
                audit(db, "manual_export_reserved", batch_id, {"email_ids": [r["id"] for r in selected]})
        else:
            return {"dry_run": dry_run, "emails": 0, "skipped": skipped, "sent": False}
    if dry_run:
        return {"dry_run": True, "emails": len(selected), "existing_batch": next(iter(existing_batches), None), "skipped": skipped, "sent": False}
    return {**restore_batch(db, batch_id, home, now=now), "skipped": skipped}


def check_confirmation(db, email, lead, now, note):
    plain(note, "Manual-send confirmation note")
    settings = current_settings(db)
    validate_stored(db, email["id"], settings)
    due = due_at(db, email, settings)
    if due and due > now:
        raise PipelineError("Follow-up is not due yet")
    reservation = db.execute("SELECT * FROM export_items WHERE email_id=? AND revision=? AND status='pending'", (email["id"], email["revision"])).fetchone()
    if not reservation or reservation["fingerprint"] != approval_fingerprint(db, "email", email):
        raise PipelineError("Manual confirmation requires a current approved CSV export")
    if email["kind"] == "initial" and available_slots(db, settings, now, exclude_email=email["id"]) <= 0:
        raise PipelineError("Daily send cap reached")
    return settings
