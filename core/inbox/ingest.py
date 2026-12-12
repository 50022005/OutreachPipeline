import hashlib
import json
from pathlib import Path

from core.orchestrator.config import PipelineError, private_file
from core.orchestrator.database import transaction
from core.orchestrator.workflow import TRANSITIONS, _suppress, _transition, audit, entity, is_suppressed
from core.inbox.parsing import MAX_MESSAGE_BYTES, normalize
from core.inbox.triage import CLASSES, IGNORED, RESPONDABLE, SUPPRESSING, classify


def _contact_leads(db, address):
    return db.execute("SELECT DISTINCT l.* FROM leads l JOIN emails e ON e.lead_id=l.id "
                      "WHERE lower(l.contact_email)=? AND e.status='sent' AND e.sent_at IS NOT NULL ORDER BY l.id", (address.casefold(),)).fetchall()


def correlate(db, message):
    if message["duplicate_from_header"] or len(message["from"]) != 1:
        return None, "Sender is missing or ambiguous"
    auth = message["headers"].get("Authentication-Results", "").lower()
    if "dmarc=fail" in auth or "dkim=fail" in auth:
        return None, "Reported sender authentication failure; human review required"
    reports = message["reports"]
    if reports:
        recipients = {r["recipient"] for r in reports}
        if len(recipients) != 1:
            return None, "Multi-recipient delivery report requires human review"
        matches = _contact_leads(db, next(iter(recipients)))
        return (matches[0], "Structured delivery recipient matched") if len(matches) == 1 else (None, "Delivery recipient is unknown or ambiguous")
    sender = message["from"][0]
    references = message["in_reply_to"] + message["references"]
    linked = set()
    for reference in references:
        row = db.execute("SELECT e.lead_id FROM outbound_receipts r JOIN emails e ON e.id=r.email_id WHERE r.message_id=? AND e.status='sent'", (reference,)).fetchone()
        if row:
            linked.add(row["lead_id"])
    if linked:
        if len(linked) != 1:
            return None, "Thread references point to more than one lead"
        lead = entity(db, "lead", linked.pop())
        if not lead["contact_email"] or lead["contact_email"].casefold() != sender:
            return None, "Thread sender is not the publicly sourced contact; no new address is inferred"
        return lead, "Matched recorded outbound Message-ID and published sender"
    matches = _contact_leads(db, sender)
    return (matches[0], "Unique published sender with a confirmed outgoing message; thread not verified") if len(matches) == 1 else (None, "Sender is unknown, uncontacted, or ambiguous")


def _apply(db, reply_id, classification, reason):
    reply = db.execute("SELECT * FROM replies WHERE id=?", (reply_id,)).fetchone()
    lead = entity(db, "lead", reply["lead_id"])
    db.execute("UPDATE replies SET classification=?,summary=? WHERE id=?", (classification if classification != "unknown" else None, reason, reply_id))
    if classification in SUPPRESSING:
        _suppress(db, lead["contact_email"], classification + ": " + reason)
    elif classification not in IGNORED:
        db.execute("UPDATE export_items SET status='revoked' WHERE status='pending' AND email_id IN (SELECT id FROM emails WHERE lead_id=? AND status!='sent')", (lead["id"],))
        db.execute("UPDATE emails SET scheduled_at=NULL WHERE lead_id=? AND kind='followup' AND status!='sent'", (lead["id"],))
        if not is_suppressed(db, lead):
            if "replied" in TRANSITIONS.get(lead["status"], set()):
                _transition(db, lead["id"], "replied")
                lead = entity(db, "lead", lead["id"])
            if classification in TRANSITIONS.get(lead["status"], set()) and classification in RESPONDABLE:
                _transition(db, lead["id"], classification)
    audit(db, "reply_triaged", reply_id, {"classification": classification, "reason": reason})


def _known_safety(db, message, classification):
    """An unambiguous published address can opt out without a unique lead/thread."""
    if message["duplicate_from_header"] or len(message["from"]) != 1:
        return []
    auth = message["headers"].get("Authentication-Results", "").lower()
    if "dmarc=fail" in auth or "dkim=fail" in auth:
        return []
    addresses = []
    if message["reports"]:
        addresses = [r["recipient"] for r in message["reports"] if r["complaint"] or r["action"] == "failed" and r["status"].startswith("5.")]
    elif classification in SUPPRESSING:
        addresses = message["from"]
    applied = []
    for address in sorted(set(addresses)):
        if _contact_leads(db, address):
            _suppress(db, address, "Inbox safety: " + classification)
            applied.append(address)
    return applied


def ingest(db, raw, *, source="operator_import", home=None, settings=None, dry_run=False):
    message = normalize(raw)
    key = message["message_id"] or "content:" + message["content_hash"]
    ident = "inbox-" + hashlib.sha256((key + message["content_hash"]).encode()).hexdigest()[:24]
    context = __import__("contextlib").nullcontext() if dry_run else transaction(db)
    with context:
        classification, summary = classify(message)
        existing = db.execute("SELECT * FROM inbox_messages WHERE message_key=?", (key,)).fetchone()
        if existing:
            if existing["content_hash"] != message["content_hash"]:
                collision_key = "collision:" + ident
                duplicate = db.execute("SELECT 1 FROM inbox_messages WHERE message_key=?", (collision_key,)).fetchone()
                actions = []
                if not dry_run:
                    if not duplicate:
                        actions = _known_safety(db, message, classification)
                        db.execute("INSERT INTO inbox_messages(id,message_key,content_hash,normalized,source,disposition,reason) VALUES(?,?,?,?,?,'quarantined','Message-ID collision')",
                                   (ident, collision_key, message["content_hash"], json.dumps(message), source))
                        audit(db, "inbox_collision", existing["id"], {"source": source, "new_hash": message["content_hash"]})
                return {"id": ident, "disposition": "quarantined", "reason": "Message-ID reused for different content", "safety_suppressed": actions, "duplicate": bool(duplicate), "dry_run": dry_run}
            return {"id": existing["id"], "reply_id": existing["reply_id"], "disposition": existing["disposition"], "duplicate": True, "dry_run": dry_run}
        lead, reason = correlate(db, message)
        reply_id = "reply-" + ident[6:] if lead else None
        disposition = "linked" if lead else "quarantined"
        result = {"id": ident, "reply_id": reply_id, "lead_id": lead["id"] if lead else None,
                  "disposition": disposition, "classification": classification if lead else None,
                  "reason": summary if lead else reason, "correlation": reason, "dry_run": dry_run}
        if dry_run:
            return result
        if lead:
            db.execute("INSERT INTO replies(id,lead_id,message_id,raw_body) VALUES(?,?,?,?)", (reply_id, lead["id"], key, message["body"]))
        db.execute("INSERT INTO inbox_messages(id,message_key,content_hash,normalized,source,reply_id,disposition,reason) VALUES(?,?,?,?,?,?,?,?)",
                   (ident, key, message["content_hash"], json.dumps(message), source, reply_id, disposition, reason))
        if lead:
            _apply(db, reply_id, classification, summary)
        else:
            result["safety_suppressed"] = _known_safety(db, message, classification)
        audit(db, "inbox_captured", ident, {"source": source, "disposition": disposition, "reason": reason})
    if home:
        path = private_file(home, f"inbox/{ident}/message.json")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(message, indent=2), encoding="utf-8")
    if lead and classification in RESPONDABLE and settings:
        from core.inbox.responses import response_template, save_response
        try:
            draft = save_response(db, response_template(db, reply_id), settings, home=home)
            result["draft_id"] = draft["id"]
        except PipelineError as exc:
            result["draft_error"] = str(exc)
    return result


def import_file(db, path, **kwargs):
    path = Path(path).resolve()
    if path.suffix.lower() != ".eml" or any(p.lower().startswith(".env") for p in path.parts):
        raise PipelineError("Inbox import accepts an explicitly selected .eml file only")
    if path.stat().st_size > MAX_MESSAGE_BYTES:
        raise PipelineError("Inbox message exceeds 2 MB limit")
    return ingest(db, path.read_bytes(), source="file:" + path.name, **kwargs)


def import_maildir(db, path, *, limit=50, **kwargs):
    root = Path(path).resolve()
    if any(p.lower().startswith(".env") for p in root.parts):
        raise PipelineError("Credential directories cannot be imported as Maildir")
    if not 1 <= limit <= 50 or not all((root / name).is_dir() for name in ("cur", "new")):
        raise PipelineError("Select a Maildir with cur/new folders and a limit of 1–50")
    output = []
    for directory in (root / "new", root / "cur"):
        for item in sorted(directory.iterdir()):
            if len(output) >= limit:
                return output
            if not item.is_file() or not item.resolve().is_relative_to(root) or item.name.lower().startswith(".env"):
                continue
            stat = item.stat()
            source_key = hashlib.sha256(json.dumps([str(root), item.name, stat.st_mtime_ns, stat.st_size]).encode()).hexdigest()
            if db.execute("SELECT 1 FROM inbox_seen_sources WHERE source_key=?", (source_key,)).fetchone():
                continue
            if stat.st_size > MAX_MESSAGE_BYTES:
                ident = "inbox-" + source_key[:24]
                metadata = {"capture_error": "Message exceeds 2 MB", "metadata_only": True, "size": stat.st_size, "filename": item.name}
                if not kwargs.get("dry_run"):
                    with transaction(db):
                        encoded = json.dumps(metadata, sort_keys=True)
                        db.execute("INSERT OR IGNORE INTO inbox_messages(id,message_key,content_hash,normalized,source,disposition,reason) VALUES(?,?,?,?,?,'quarantined','Message exceeds 2 MB')",
                                   (ident, "oversize:" + source_key, hashlib.sha256(encoded.encode()).hexdigest(), encoded, "maildir:" + item.name))
                        db.execute("INSERT OR IGNORE INTO inbox_seen_sources(source_key,inbox_id) VALUES(?,?)", (source_key, ident))
                        audit(db, "inbox_oversized", ident, {"source": "maildir", "size": stat.st_size})
                output.append({"id": ident, "source": item.name, "disposition": "quarantined", "reason": "Message exceeds 2 MB"})
                continue
            result = ingest(db, item.read_bytes(), source="maildir:" + item.name, **kwargs)
            output.append(result)
            if not kwargs.get("dry_run"):
                with transaction(db):
                    db.execute("INSERT OR IGNORE INTO inbox_seen_sources(source_key,inbox_id) VALUES(?,?)", (source_key, result["id"]))
    return output


def triage_reply(db, reply_id, classification, note, *, actor="human"):
    from core.outreach.contracts import plain
    plain(note, "Human triage note")
    if classification not in CLASSES:
        raise PipelineError("Unsupported reply classification")
    with transaction(db):
        row = db.execute("SELECT normalized FROM inbox_messages WHERE reply_id=?", (reply_id,)).fetchone()
        if not row:
            raise PipelineError("Unknown captured reply")
        safety, reason = classify(json.loads(row["normalized"]))
        if safety in SUPPRESSING and classification != safety:
            raise PipelineError("A stop request or permanent delivery failure cannot be downgraded")
        if safety in IGNORED and classification != safety:
            raise PipelineError("An automated message cannot be promoted to a real reply")
        if classification in IGNORED | {"hard_bounce", "soft_bounce"} and classification != safety:
            raise PipelineError("Operational reply types need matching verified message/report evidence")
        _apply(db, reply_id, classification, ("Human triage: " if actor == "human" else "Model triage: ") + note)
    return {"reply_id": reply_id, "classification": classification}


def list_replies(db, *, reply_id=None, limit=20):
    if not 1 <= limit <= 100:
        raise PipelineError("Inbox review limit must be 1–100")
    rows = db.execute("SELECT i.*,r.lead_id,r.classification,r.summary,r.raw_body FROM inbox_messages i "
                      "LEFT JOIN replies r ON r.id=i.reply_id " + ("WHERE i.reply_id=? " if reply_id else "") +
                      "ORDER BY i.rowid DESC LIMIT ?", (reply_id, limit) if reply_id else (limit,)).fetchall()
    return {"messages": [{**{k: row[k] for k in row.keys() if k != "normalized"}, "message": json.loads(row["normalized"])} for row in rows],
            "skipped": [dict(r) for r in db.execute("SELECT * FROM inbox_skipped ORDER BY rowid DESC LIMIT ?", (limit,))]}
