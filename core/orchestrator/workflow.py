from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re
from urllib.parse import urlparse

from core.orchestrator.config import PipelineError
from core.orchestrator.database import transaction
from core.orchestrator.security import redact


TRANSITIONS = {
    "new": {"researched", "rejected"},
    "researched": {"qualified", "rejected"},
    "qualified": {"email_drafted", "rejected"},
    "email_drafted": {"email_approved"},
    "email_approved": {"sent"},
    "sent": {"followup_1", "replied"},
    "followup_1": {"followup_2", "replied"},
    "followup_2": {"followup_3", "replied"},
    "followup_3": {"closed_no_reply", "replied"},
    "replied": {"interested", "not_interested", "question", "unsubscribe", "out_of_office", "wrong_person", "spam_complaint"},
    "question": {"interested", "not_interested", "unsubscribe"},
    "wrong_person": {"interested", "not_interested", "unsubscribe"},
    "out_of_office": {"replied"},
    "interested": {"spec_drafted"},
    "spec_drafted": {"spec_approved"},
    "spec_approved": {"quoted"},
    "quoted": {"client_accepted"},
    "client_accepted": {"building"},
    "building": {"qa_passed", "qa_failed"},
    "qa_failed": {"building"},
    "qa_passed": {"delivered"},
    "delivered": {"closed_won"},
}
TABLES = {"lead": "leads", "email": "emails", "spec": "specs", "build": "builds"}
GATES = {"G1": "lead", "G2": "email", "G3": "email", "G4": "spec", "G5": "build"}


def audit(db, action, entity_id, details):
    db.execute("INSERT INTO audit_events(action,entity_id,details) VALUES(?,?,?)",
               (action, entity_id, redact(json.dumps(details, sort_keys=True))))


def entity(db, kind, ident):
    if kind not in TABLES:
        raise PipelineError("Unknown approval entity type")
    row = db.execute(f"SELECT * FROM {TABLES[kind]} WHERE id=?", (ident,)).fetchone()
    if row is None:
        raise PipelineError(f"Unknown {kind}: {ident}")
    return row


def fingerprint(row):
    # Status/timestamps change during workflow progression; content changes invalidate approval.
    content = {k: row[k] for k in row.keys() if k not in {"status", "scheduled_at", "sent_at", "created_at"}}
    return hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()


def artefact_digest(db, value):
    home = Path(db.execute("PRAGMA database_list").fetchone()[2]).resolve().parent
    path = (home / value).resolve()
    if not path.is_relative_to(home) or not path.exists():
        raise PipelineError("Approval artefact must exist inside private state")
    files = sorted(path.rglob("*")) if path.is_dir() else [path]
    digest = hashlib.sha256()
    total = 0
    count = 0
    for file in files:
        if not file.is_file():
            continue
        if not file.resolve().is_relative_to(home) or any(p.startswith(".env") for p in file.parts):
            raise PipelineError("Approval artefact cannot include secrets or escape private state")
        total += file.stat().st_size
        if total > 8_000_000:
            raise PipelineError("Approval artefact too large; narrow the spec/report directory")
        digest.update(str(file.relative_to(path) if path.is_dir() else file.name).encode())
        digest.update(file.read_bytes())
        count += 1
    if not count:
        raise PipelineError("Approval artefact is empty")
    return digest.hexdigest()


def approval_fingerprint(db, kind, row):
    snapshot = {"entity": fingerprint(row)}
    if kind == "lead":
        for table in ("evidence", "matches"):
            snapshot[table] = [dict(r) for r in db.execute(f"SELECT * FROM {table} WHERE lead_id=? ORDER BY id", (row["id"],))]
        # Old v1 databases can still be inspected read-only before migration.
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='research_sources'").fetchone():
            snapshot["research_sources"] = [dict(r) for r in db.execute(
                "SELECT * FROM research_sources WHERE lead_id=? ORDER BY id", (row["id"],))]
            snapshot["research"] = [dict(r) for r in db.execute("SELECT * FROM lead_research WHERE lead_id=?", (row["id"],))]
    elif kind == "email" and db.execute("SELECT 1 FROM sqlite_master WHERE name='email_drafts'").fetchone():
        metadata = db.execute("SELECT * FROM email_drafts WHERE email_id=?", (row["id"],)).fetchone()
        if metadata:
            snapshot["draft"] = dict(metadata)
            snapshot["lead"] = approval_fingerprint(db, "lead", entity(db, "lead", row["lead_id"]))
            if row["kind"] == "reply" and db.execute("SELECT 1 FROM sqlite_master WHERE name='reply_drafts'").fetchone():
                mapping = db.execute("SELECT reply_id FROM reply_drafts WHERE email_id=?", (row["id"],)).fetchone()
                if mapping:
                    snapshot["incoming"] = [dict(r) for r in db.execute("SELECT * FROM replies WHERE id=?", (mapping["reply_id"],))]
                    snapshot["capture"] = [dict(r) for r in db.execute("SELECT * FROM inbox_messages WHERE reply_id=?", (mapping["reply_id"],))]
                    snapshot["latest_reply"] = [dict(r) for r in db.execute("SELECT * FROM replies WHERE lead_id=? AND (classification IS NULL OR classification NOT IN ('out_of_office','auto_reply')) ORDER BY rowid DESC LIMIT 1", (row["lead_id"],))]
    elif kind == "spec":
        snapshot["contents"] = artefact_digest(db, row["path"])
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='spec_documents'").fetchone():
            metadata = db.execute("SELECT * FROM spec_documents WHERE spec_id=?", (row["id"],)).fetchone()
            if metadata:
                from core.solution.validation import configuration, digest
                from core.outreach.contracts import identity
                from core.outreach.drafts import current_settings
                snapshot["contract"] = dict(metadata)
                snapshot["current_pricing"] = digest(configuration(db))
                snapshot["current_identity"] = digest(identity(current_settings(db)))
                snapshot["current_lead"] = approval_fingerprint(db, "lead", entity(db, "lead", row["lead_id"]))
                snapshot["current_references"] = {}
                for reference in json.loads(metadata["bindings"])["references"]:
                    ref_kind, ref_id = reference.split(":", 1)
                    table = "evidence" if ref_kind == "evidence" else "replies"
                    source = db.execute(f"SELECT * FROM {table} WHERE id=? AND lead_id=?", (ref_id, row["lead_id"])).fetchone()
                    value = dict(source) if source else None
                    if ref_kind == "reply":
                        captured = db.execute("SELECT normalized,content_hash FROM inbox_messages WHERE reply_id=?", (ref_id,)).fetchone()
                        value = {"reply": value, "capture": dict(captured) if captured else None}
                    snapshot["current_references"][reference] = digest(value)
    elif kind == "build":
        reports = db.execute("SELECT * FROM qa_reports WHERE build_id=? ORDER BY round", (row["id"],)).fetchall()
        snapshot["qa"] = [{**dict(r), "contents": artefact_digest(db, r["report_path"])} for r in reports]
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='build_documents'").fetchone():
            managed = db.execute("SELECT * FROM build_documents WHERE build_id=?", (row["id"],)).fetchone()
            if managed:
                from core.builds.repository import git, tree_hash
                from core.solution.validation import thread_hash
                snapshot["build_contract"] = dict(managed)
                snapshot["current_code"] = tree_hash(Path(row["repo_path"]))
                snapshot["current_commit"] = git(Path(row["repo_path"]), "rev-parse", "HEAD")
                snapshot["current_spec"] = approval_fingerprint(db, "spec", entity(db, "spec", row["spec_id"]))
                snapshot["current_client_thread"] = thread_hash(db, row["lead_id"], acceptance=True)
                snapshot["executions"] = [dict(r) for r in db.execute("SELECT e.* FROM qa_executions e JOIN qa_reports q ON q.id=e.report_id WHERE q.build_id=? ORDER BY q.round", (row["id"],))]
                snapshot["qa_files"] = [artefact_digest(db, str(Path(r["report_path"]).parent)) for r in reports]
                snapshot["trial"] = [dict(r) for r in db.execute("SELECT * FROM product_trials WHERE build_id=? ORDER BY id DESC LIMIT 1", (row["id"],))]
    return hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest()


def approved(db, gate, kind, ident):
    row = entity(db, kind, ident)
    last = db.execute("SELECT * FROM approvals WHERE gate=? AND entity_type=? AND entity_id=? ORDER BY id DESC LIMIT 1",
                      (gate, kind, ident)).fetchone()
    return bool(last and last["decision"] == "approved" and last["revision"] == row["revision"] and last["fingerprint"] == approval_fingerprint(db, kind, row))


def record_approval(db, gate, kind, ident, decision, note):
    if GATES.get(gate) != kind or decision not in {"approved", "rejected"} or not note.strip():
        raise PipelineError("Approval requires the correct gate/entity, a decision, and a human note")
    with transaction(db):
        row = entity(db, kind, ident)
        if gate == "G1" and row["status"] != "qualified":
            raise PipelineError("G1 requires a qualified lead")
        if kind == "email":
            if (gate == "G3") != (row["kind"] == "reply"):
                raise PipelineError("Replies require G3; initial/follow-up messages require G2")
            if row["status"] == "sent":
                raise PipelineError("Cannot approve or reject a message already sent")
            if gate in {"G2", "G3"} and decision == "approved" and db.execute("SELECT 1 FROM sqlite_master WHERE name='email_drafts'").fetchone():
                if db.execute("SELECT 1 FROM email_drafts WHERE email_id=?", (ident,)).fetchone():
                    from core.outreach.drafts import validate_stored
                    validate_stored(db, ident)
        managed_spec = (kind == "spec" and db.execute("SELECT 1 FROM sqlite_master WHERE name='spec_documents'").fetchone()
                        and db.execute("SELECT 1 FROM spec_documents WHERE spec_id=?", (ident,)).fetchone())
        if managed_spec:
            if latest_spec(db, row["lead_id"])["id"] != ident:
                raise PipelineError("G4 decisions apply to the latest specification version only")
            if entity(db, "lead", row["lead_id"])["status"] not in {"spec_drafted", "spec_approved"}:
                raise PipelineError("G4 review requires the specification-review stage")
            if decision == "approved":
                from core.solution.service import validate_current
                validate_current(db, ident, ready=True, current_thread=True)
        if gate == "G5":
            lead = entity(db, "lead", row["lead_id"])
            report = db.execute("SELECT passed FROM qa_reports WHERE build_id=? ORDER BY round DESC LIMIT 1", (ident,)).fetchone()
            if lead["status"] != "qa_passed" or not report or not report["passed"]:
                raise PipelineError("G5 requires a passed QA report and lead awaiting delivery")
            if decision == "approved" and db.execute("SELECT 1 FROM sqlite_master WHERE name='build_documents'").fetchone() and db.execute("SELECT 1 FROM build_documents WHERE build_id=?", (ident,)).fetchone():
                from core.builds.delivery import ready
                ready(db, ident)
        db.execute("INSERT INTO approvals(gate,entity_type,entity_id,revision,fingerprint,decision,note) VALUES(?,?,?,?,?,?,?)",
                   (gate, kind, ident, row["revision"], approval_fingerprint(db, kind, row), decision, redact(note)))
        if kind in {"email", "spec"}:
            db.execute(f"UPDATE {TABLES[kind]} SET status=? WHERE id=?", (decision, ident))
        if managed_spec:
            if decision == "approved" and entity(db, "lead", row["lead_id"])["status"] == "spec_drafted":
                _transition(db, row["lead_id"], "spec_approved")
            elif decision == "rejected" and entity(db, "lead", row["lead_id"])["status"] == "spec_approved":
                db.execute("UPDATE leads SET status='spec_drafted' WHERE id=?", (row["lead_id"],))
        if kind == "email" and db.execute("SELECT 1 FROM sqlite_master WHERE name='export_items'").fetchone():
            if decision == "rejected":
                db.execute("UPDATE export_items SET status='revoked' WHERE email_id=? AND status='pending'", (ident,))
            elif (row["kind"] == "initial" and db.execute("SELECT 1 FROM email_drafts WHERE email_id=?", (ident,)).fetchone()
                  and entity(db, "lead", row["lead_id"])["status"] == "email_drafted"):
                _transition(db, row["lead_id"], "email_approved")
        audit(db, "human_approval", ident, {"gate": gate, "decision": decision})


def normalize_contact(value):
    value = value.strip().casefold().rstrip(".")
    if not value or any(c.isspace() for c in value) or value.count("@") > 1:
        raise PipelineError("Invalid email or domain")
    return value


def is_suppressed(db, lead):
    email = normalize_contact(lead["contact_email"]) if lead["contact_email"] else ""
    domain = email.rsplit("@", 1)[-1]
    company_domain = lead["domain"].casefold()
    return lead["status"] == "suppressed" or bool(db.execute(
        "SELECT 1 FROM suppression WHERE email_or_domain IN (?,?,?)", (email, domain, company_domain)).fetchone())


def _suppress(db, value, reason):
    value = normalize_contact(value)
    db.execute("INSERT OR IGNORE INTO suppression(email_or_domain,reason) VALUES(?,?)", (value, redact(reason)))
    for lead in db.execute("SELECT * FROM leads").fetchall():
        if is_suppressed(db, lead):
            db.execute("UPDATE leads SET status='suppressed' WHERE id=?", (lead["id"],))
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='export_items'").fetchone():
        db.execute("UPDATE export_items SET status='revoked' WHERE status='pending' AND email_id IN "
                   "(SELECT e.id FROM emails e JOIN leads l ON l.id=e.lead_id WHERE l.status='suppressed')")
    audit(db, "suppress", value, {"reason": reason})


def suppress(db, value, reason):
    if not reason.strip():
        raise PipelineError("Suppression needs a reason")
    with transaction(db):
        _suppress(db, value, reason)


def create_lead(db, ident, company, website, email=None):
    domain = urlparse(website).hostname
    if not domain or urlparse(website).scheme not in {"http", "https"}:
        raise PipelineError("Website must be an HTTP(S) URL")
    domain = domain.lower().removeprefix("www.")
    if email and not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
        raise PipelineError("Invalid business email")
    with transaction(db):
        existing = db.execute("SELECT id FROM leads WHERE domain=?", (domain,)).fetchone()
        if existing:
            return existing["id"]
        db.execute("INSERT INTO leads(id,company,domain,contact_email) VALUES(?,?,?,?)", (ident, company, domain, email))
        if is_suppressed(db, entity(db, "lead", ident)):
            db.execute("UPDATE leads SET status='suppressed' WHERE id=?", (ident,))
        audit(db, "lead_created", ident, {"domain": domain})
    return ident


def require_approval(db, gate, kind, ident):
    if not approved(db, gate, kind, ident):
        raise PipelineError(f"Current {gate} approval required for {kind} {ident}")


def latest_spec(db, lead_id):
    spec = db.execute("SELECT * FROM specs WHERE lead_id=? ORDER BY version DESC LIMIT 1", (lead_id,)).fetchone()
    if spec is None:
        raise PipelineError("No specification exists")
    return spec


def _transition(db, ident, target, *, sending=False):
    lead = entity(db, "lead", ident)
    if target == "suppressed":
        _suppress(db, lead["contact_email"] or lead["domain"], "Explicit suppression")
        return
    if is_suppressed(db, lead):
        raise PipelineError("Suppressed leads cannot advance")
    if target not in TRANSITIONS.get(lead["status"], set()):
        raise PipelineError(f"Illegal transition: {lead['status']} -> {target}")
    if target == "qualified":
        match = db.execute("SELECT 1 FROM matches WHERE lead_id=? AND confidence>=0.6", (ident,)).fetchone()
        evidence = db.execute("SELECT 1 FROM evidence WHERE lead_id=? AND length(trim(quote))>0 AND source_url LIKE 'http%'", (ident,)).fetchone()
        if not match or not evidence or not lead["contact_email"] or not lead["contact_source_url"]:
            raise PipelineError("Qualification requires evidence, offer match, and publicly sourced contact")
    if target in {"email_drafted", "email_approved"}:
        require_approval(db, "G1", "lead", ident)
    if target == "email_approved":
        email = db.execute("SELECT id FROM emails WHERE lead_id=? AND kind='initial'", (ident,)).fetchone()
        if not email:
            raise PipelineError("Initial email missing")
        require_approval(db, "G2", "email", email["id"])
    if target in {"sent", "followup_1", "followup_2", "followup_3"} and not sending:
        raise PipelineError("Use the sender service to record a confirmed send")
    if target in {"spec_approved", "quoted", "client_accepted", "building"}:
        spec = latest_spec(db, ident)
        require_approval(db, "G4", "spec", spec["id"])
        managed = (db.execute("SELECT 1 FROM sqlite_master WHERE name='spec_documents'").fetchone()
                   and db.execute("SELECT 1 FROM spec_documents WHERE spec_id=?", (spec["id"],)).fetchone())
        if managed:
            from core.solution.service import validate_current
            validate_current(db, spec["id"], ready=True, current_thread=target in {"spec_approved", "quoted"})
            if target == "quoted":
                confirmation = db.execute("SELECT fingerprint FROM quote_confirmations WHERE spec_id=?", (spec["id"],)).fetchone()
                if not confirmation or confirmation["fingerprint"] != approval_fingerprint(db, "spec", spec):
                    raise PipelineError("Record the approved quote's actual manual handoff first")
            if target in {"client_accepted", "building"}:
                from core.solution.handoff import validate_acceptance
                validate_acceptance(db, spec["id"])
            if target == "building" and db.execute("SELECT 1 FROM sqlite_master WHERE name='build_documents'").fetchone():
                active = db.execute("SELECT b.id,b.status FROM builds b JOIN build_documents d ON d.build_id=b.id WHERE b.lead_id=? AND b.spec_id=? ORDER BY b.rowid DESC LIMIT 1", (ident, spec["id"])).fetchone()
                if not active or active["status"] != "building":
                    raise PipelineError("Use the build service to commit an accepted-spec build or repair")
                from core.builds.service import validate_build
                validate_build(db, active["id"])
    if target in {"qa_passed", "qa_failed", "delivered"}:
        build = db.execute("SELECT * FROM builds WHERE lead_id=? ORDER BY rowid DESC LIMIT 1", (ident,)).fetchone()
        if not build:
            raise PipelineError("Build missing")
        report = db.execute("SELECT * FROM qa_reports WHERE build_id=? ORDER BY round DESC LIMIT 1", (build["id"],)).fetchone()
        if not report or bool(report["passed"]) != (target != "qa_failed"):
            raise PipelineError("Latest QA report does not support this transition")
        managed_build = (db.execute("SELECT 1 FROM sqlite_master WHERE name='build_documents'").fetchone()
                         and db.execute("SELECT 1 FROM build_documents WHERE build_id=?", (build["id"],)).fetchone())
        if managed_build:
            from core.builds.qa import validate_report
            validate_report(db, build["id"], require_pass=target != "qa_failed")
        if target == "delivered":
            spec = latest_spec(db, ident)
            if build["spec_id"] != spec["id"]:
                raise PipelineError("Build does not match the latest specification")
            require_approval(db, "G4", "spec", spec["id"])
            require_approval(db, "G5", "build", build["id"])
            if managed_build:
                confirmation = db.execute("SELECT fingerprint FROM delivery_confirmations WHERE build_id=?", (build["id"],)).fetchone()
                if not confirmation or confirmation["fingerprint"] != approval_fingerprint(db, "build", build):
                    raise PipelineError("Record actual manual delivery of the approved export first")
    if target == "building" and lead["status"] == "qa_failed":
        rounds = db.execute("SELECT MAX(q.round) FROM qa_reports q JOIN builds b ON q.build_id=b.id WHERE b.lead_id=?", (ident,)).fetchone()[0]
        if rounds and rounds >= 3:
            raise PipelineError("Three QA rounds exhausted; human escalation required")
    if target in {"not_interested", "unsubscribe", "spam_complaint"}:
        _suppress(db, lead["contact_email"] or lead["domain"], target)
        return
    db.execute("UPDATE leads SET status=? WHERE id=?", (target, ident))
    audit(db, "transition", ident, {"from": lead["status"], "to": target})


def transition(db, ident, target):
    with transaction(db):
        _transition(db, ident, target)


def sendable(db, email_id, *, _gmail_attempt=None):
    email = entity(db, "email", email_id)
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='gmail_sends'").fetchone():
        pending = db.execute("SELECT id FROM gmail_sends WHERE email_id=? AND status IN ('dispatching','uncertain','sent')", (email_id,)).fetchone()
        if pending and pending["id"] != _gmail_attempt:
            raise PipelineError("Gmail send already attempted; reconcile its receipt instead of sending again")
    lead = entity(db, "lead", email["lead_id"])
    if is_suppressed(db, lead):
        raise PipelineError("Recipient is suppressed")
    if not lead["contact_email"]:
        raise PipelineError("Recipient email missing")
    if email["status"] != "approved":
        raise PipelineError("Only approved emails may be exported or sent")
    require_approval(db, "G1", "lead", lead["id"])
    require_approval(db, "G3" if email["kind"] == "reply" else "G2", "email", email_id)
    return email, lead


def confirm_manual_send(db, email_id, *, now=None, note=None, message_id=None):
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise PipelineError("Send time must include a timezone")
    now = now.astimezone(timezone.utc)
    if message_id is not None:
        from core.inbox.parsing import message_id as validate_message_id
        validate_message_id(message_id)
    with transaction(db):
        _record_send(db, email_id, now, note, message_id)


def _record_send(db, email_id, now, note, message_id=None, *, gmail_attempt=None):
    """Shared gated state update; callers own the write transaction and proof."""
    email, lead = sendable(db, email_id, _gmail_attempt=gmail_attempt)
    managed = (db.execute("SELECT 1 FROM sqlite_master WHERE name='email_drafts'").fetchone()
               and db.execute("SELECT 1 FROM email_drafts WHERE email_id=?", (email_id,)).fetchone())
    if managed:
        from core.outreach.delivery import check_confirmation
        outreach_settings = check_confirmation(db, email, lead, now, note)
    if email["kind"] == "initial":
        day_start = now.replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
        day_end = (now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)).isoformat()
        count = db.execute("SELECT COUNT(*) FROM emails WHERE kind='initial' AND sent_at>=? AND sent_at<?", (day_start, day_end)).fetchone()[0]
        if count >= 20:
            raise PipelineError("Daily cap of 20 new emails reached (UTC day)")
        _transition(db, lead["id"], "sent", sending=True)
    elif email["kind"] == "followup":
        if not 1 <= email["sequence"] <= 3:
            raise PipelineError("Maximum three follow-ups")
        last = db.execute("SELECT sent_at FROM emails WHERE lead_id=? AND sent_at IS NOT NULL ORDER BY sent_at DESC LIMIT 1", (lead["id"],)).fetchone()
        if not last or now - datetime.fromisoformat(last["sent_at"]) < timedelta(days=4):
            raise PipelineError("Follow-ups require four days after the last message")
        _transition(db, lead["id"], f"followup_{email['sequence']}", sending=True)
    db.execute("UPDATE emails SET status='sent',sent_at=? WHERE id=?", (now.isoformat(), email_id))
    if message_id is not None:
        db.execute("INSERT INTO outbound_receipts(email_id,message_id) VALUES(?,?)", (email_id, message_id))
    if managed:
        db.execute("UPDATE export_items SET status='confirmed' WHERE email_id=? AND revision=? AND status='pending'", (email_id, email["revision"]))
        from core.outreach.delivery import schedule
        schedule(db, outreach_settings, lead_id=lead["id"])
    audit(db, "gmail_send_confirmed" if gmail_attempt else "manual_send_confirmed", email_id,
          {"sent_at": now.isoformat(), "connector_note" if gmail_attempt else "human_note": note,
           **({"gmail_attempt": gmail_attempt} if gmail_attempt else {})})
