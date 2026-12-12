import hashlib
import json
import re

from core.orchestrator.config import PipelineError, private_file
from core.orchestrator.database import transaction
from core.orchestrator.workflow import _transition, approval_fingerprint, audit, entity, require_approval
from core.outreach.contracts import plain
from core.outreach.drafts import home_of
from core.research.pages import clean
from core.solution.documents import money
from core.solution.service import validate_current
from core.solution.validation import thread_hash


def export_quote(db, spec_id, *, dry_run=False):
    manager = __import__("contextlib").nullcontext() if dry_run else transaction(db)
    with manager:
        row, payload, checked = validate_current(db, spec_id, ready=True, current_thread=True)
        require_approval(db, "G4", "spec", spec_id)
        lead = entity(db, "lead", row["lead_id"])
        if lead["status"] != "spec_approved":
            raise PipelineError("Quote handoff starts from the current G4-approved specification")
        metadata = db.execute("SELECT files FROM spec_documents WHERE spec_id=?", (spec_id,)).fetchone()
        content = json.loads(metadata["files"])["client_proposal.md"]
        fingerprint = approval_fingerprint(db, "spec", row)
        relative = f"exports/{spec_id}-proposal.md"
        path = private_file(home_of(db), relative)
        checksum = hashlib.sha256(content.encode()).hexdigest()
        if not dry_run:
            existing = db.execute("SELECT * FROM quote_exports WHERE spec_id=?", (spec_id,)).fetchone()
            if existing and (existing["fingerprint"] != fingerprint or existing["content_hash"] != checksum):
                raise PipelineError("Quote export changed; a new specification version is required")
            if path.exists() and path.read_text(encoding="utf-8") != content:
                raise PipelineError("Existing client proposal was modified; preserve it for review")
            if not path.exists():
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("x", encoding="utf-8", newline="\n") as file:
                    file.write(content)
            db.execute("INSERT OR IGNORE INTO quote_exports(spec_id,fingerprint,path,content_hash) VALUES(?,?,?,?)", (spec_id, fingerprint, relative, checksum))
            if not existing:
                audit(db, "quote_exported_for_manual_handoff", spec_id, {"path": relative})
    return {"spec_id": spec_id, "path": str(path), "dry_run": dry_run, "sent": False}


def confirm_quoted(db, spec_id, note, *, dry_run=False):
    plain(note, "Human quote handoff note")
    manager = __import__("contextlib").nullcontext() if dry_run else transaction(db)
    with manager:
        row, _, _ = validate_current(db, spec_id, ready=True, current_thread=True)
        require_approval(db, "G4", "spec", spec_id)
        fingerprint = approval_fingerprint(db, "spec", row)
        exported = db.execute("SELECT * FROM quote_exports WHERE spec_id=?", (spec_id,)).fetchone()
        if not exported or exported["fingerprint"] != fingerprint:
            raise PipelineError("Quote must have a current approved proposal export before handoff confirmation")
        path = private_file(home_of(db), exported["path"])
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != exported["content_hash"]:
            raise PipelineError("Client proposal export is missing or altered")
        lead = entity(db, "lead", row["lead_id"])
        previous = db.execute("SELECT * FROM quote_confirmations WHERE spec_id=?", (spec_id,)).fetchone()
        if previous and lead["status"] == "quoted" and previous["fingerprint"] == fingerprint:
            return {"spec_id": spec_id, "unchanged": True, "dry_run": dry_run}
        if lead["status"] != "spec_approved":
            raise PipelineError("Quote confirmation requires the spec_approved stage")
        if not dry_run:
            db.execute("INSERT INTO quote_confirmations(spec_id,fingerprint,note) VALUES(?,?,?)", (spec_id, fingerprint, note))
            _transition(db, row["lead_id"], "quoted")
            audit(db, "manual_quote_handoff_confirmed", spec_id, {"human_note": note})
    return {"spec_id": spec_id, "quoted": not dry_run, "dry_run": dry_run}


def validate_acceptance(db, spec_id):
    row, payload, checked = validate_current(db, spec_id, ready=True)
    require_approval(db, "G4", "spec", spec_id)
    record = db.execute("SELECT * FROM client_acceptances WHERE spec_id=? ORDER BY id DESC LIMIT 1", (spec_id,)).fetchone()
    if not record or record["fingerprint"] != approval_fingerprint(db, "spec", row) or record["thread_hash"] != thread_hash(db, row["lead_id"], acceptance=True):
        raise PipelineError("Current recorded client acceptance is required; new correspondence needs fresh review")
    reply = db.execute("SELECT raw_body FROM replies WHERE id=? AND lead_id=?", (record["reply_id"], row["lead_id"])).fetchone()
    if not reply or clean(record["quote"]) not in clean(reply["raw_body"]):
        raise PipelineError("Client acceptance evidence changed")
    captured = db.execute("SELECT normalized FROM inbox_messages WHERE reply_id=? AND disposition='linked'", (record["reply_id"],)).fetchone()
    lead = entity(db, "lead", row["lead_id"])
    if not captured:
        raise PipelineError("Client acceptance source is missing")
    message = json.loads(captured["normalized"])
    if message["from"] != [lead["contact_email"].casefold()] or clean(record["quote"]) not in clean(message["new_text"]):
        raise PipelineError("Client acceptance capture changed")
    return record


def accept(db, spec_id, reply_id, quote, note, *, dry_run=False):
    plain(note, "Human client acceptance note")
    plain(quote, "Exact client acceptance excerpt")
    manager = __import__("contextlib").nullcontext() if dry_run else transaction(db)
    with manager:
        row, payload, checked = validate_current(db, spec_id, ready=True)
        require_approval(db, "G4", "spec", spec_id)
        lead = entity(db, "lead", row["lead_id"])
        confirmed = db.execute("SELECT * FROM quote_confirmations WHERE spec_id=?", (spec_id,)).fetchone()
        fingerprint = approval_fingerprint(db, "spec", row)
        if not confirmed or confirmed["fingerprint"] != fingerprint or lead["status"] not in {"quoted", "client_accepted"}:
            raise PipelineError("Record the approved quote's actual manual handoff before client acceptance")
        reply = db.execute("SELECT r.*,i.normalized FROM replies r JOIN inbox_messages i ON i.reply_id=r.id WHERE r.id=? AND r.lead_id=? AND i.disposition='linked'", (reply_id, lead["id"])).fetchone()
        latest = db.execute("SELECT id FROM replies WHERE lead_id=? AND (classification IS NULL OR classification NOT IN ('out_of_office','auto_reply')) ORDER BY rowid DESC LIMIT 1", (lead["id"],)).fetchone()
        if not reply or not latest or latest["id"] != reply_id:
            raise PipelineError("Select the latest captured real client reply for this lead")
        message = json.loads(reply["normalized"])
        if message["from"] != [lead["contact_email"].casefold()] or clean(quote) not in clean(message["new_text"]):
            raise PipelineError("Acceptance must be a new-text quote from the verified client contact")
        if (not re.search(r"\b(accept|accepted|approve|approved|agree|agreed|go ahead)\b", quote, re.I)
                or not re.search(r"\b(quote|proposal|scope|spec|version)\b", quote, re.I)
                or re.search(r"\b(not|cannot|can't|don't|reject|decline|if|unless|pending|but|however|except|assuming)\b|subject to|provided that", message["new_text"], re.I)):
            raise PipelineError("Client excerpt must explicitly and unconditionally accept the quote/scope")
        amount = money(payload["quote"]["amount_cents"], payload["quote"]["currency"]).split(" ", 1)[1]
        if not re.search(r"\b(?:version\s*|v)" + str(row["version"]) + r"\b", quote, re.I) and not re.search(r"(?<![\d.])" + re.escape(amount) + r"(?![\d.])", quote):
            raise PipelineError("Acceptance must identify this version or exact quote amount")
        snapshot = thread_hash(db, lead["id"], acceptance=True)
        previous = db.execute("SELECT * FROM client_acceptances WHERE spec_id=? ORDER BY id DESC LIMIT 1", (spec_id,)).fetchone()
        if previous and previous["reply_id"] == reply_id and previous["quote"] == quote and previous["fingerprint"] == fingerprint and previous["thread_hash"] == snapshot:
            return {"spec_id": spec_id, "unchanged": True, "dry_run": dry_run}
        if not dry_run:
            db.execute("INSERT INTO client_acceptances(spec_id,fingerprint,reply_id,quote,note,thread_hash) VALUES(?,?,?,?,?,?)", (spec_id, fingerprint, reply_id, quote, note, snapshot))
            if lead["status"] == "quoted":
                _transition(db, lead["id"], "client_accepted")
            audit(db, "client_acceptance_recorded", spec_id, {"reply_id": reply_id, "quote": quote, "human_note": note})
    return {"spec_id": spec_id, "client_accepted": not dry_run, "dry_run": dry_run, "build_started": False}
