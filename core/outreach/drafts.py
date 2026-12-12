import hashlib
import json
from pathlib import Path
import re

from core.orchestrator.config import ROOT, PipelineError, load_yaml, private_file
from core.orchestrator.database import transaction
from core.orchestrator.workflow import (approval_fingerprint, approved, audit, entity, is_suppressed, require_approval, _transition)
from core.outreach.contracts import DRAFT, identity, plain, policy, validate
from core.research.pages import clean


def home_of(db):
    return Path(db.execute("PRAGMA database_list").fetchone()[2]).resolve().parent


def current_settings(db):
    private = home_of(db) / "config/stella.yaml"
    return load_yaml(private if private.is_file() else ROOT / "config/stella.yaml")


def settings_hash(settings):
    value = {k: settings.get(k) for k in ("sender", "agency", "contact_email", "postal_address", "max_new_per_day",
                                        "max_followups", "followup_spacing_days", "outbound_mode", "external_operations_enabled")}
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def title(lead):
    return "A quick idea for " + lead["company"]


def compile_draft(db, payload, settings):
    if payload.get("kind") == "reply":
        from core.inbox.responses import compile_response
        return compile_response(db, payload, settings)
    validate(payload, DRAFT)
    limits = policy(settings)
    footer = identity(settings)
    lead = entity(db, "lead", payload["lead_id"])
    if is_suppressed(db, lead):
        raise PipelineError("Suppressed leads cannot receive drafts")
    require_approval(db, "G1", "lead", lead["id"])
    match = db.execute("SELECT * FROM matches WHERE lead_id=? AND offer_id=?", (lead["id"], payload["offer_id"])).fetchone()
    offers = load_yaml(ROOT / "workflows/stella-outreach/offers.yaml")["offers"]
    offer = next((o for o in offers if o["id"] == payload["offer_id"]), None)
    if not match or not offer:
        raise PipelineError("Draft must use the lead's approved offer match")
    if (payload["kind"] == "initial") != (payload["sequence"] == 0) or payload["sequence"] > limits["max_followups"]:
        raise PipelineError("Initial sequence must be zero; follow-ups must be within the configured cap")
    if payload["subject"] != title(lead):
        raise PipelineError("Use the non-factual subject: " + title(lead))
    plain(payload["subject"], "Subject")
    units = payload["units"]
    if payload["kind"] == "initial":
        if units[0]["role"] != "observation" or sum(u["role"] == "proposal" for u in units) != 1:
            raise PipelineError("Initial email needs an evidenced opening and exactly one proposed idea")
        questions = [u for u in units if u["role"] == "question"]
        if len(questions) != 1 or not re.search(r"\b(mockup|prototype)\b", questions[0]["text"], re.I):
            raise PipelineError("Initial ask must offer one low-commitment mockup or prototype")
    claim_map = [{"part": "subject", "role": "heading", "text": payload["subject"], "evidence_ids": []}]
    for index, unit in enumerate(units):
        text = plain(unit["text"], "Draft unit")
        if text != unit["text"]:
            raise PipelineError("Draft units cannot contain surrounding whitespace")
        if re.search(r"\b(book|schedule)\b.{0,25}\b(call|meeting)\b|\bguaranteed?\b|\blast chance\b", text, re.I):
            raise PipelineError("Draft contains an unsupported guarantee, urgency, or high-commitment ask")
        refs = []
        if unit["role"] == "observation":
            if not unit["evidence_ids"] or not unit["excerpt"]:
                raise PipelineError("Every factual observation needs evidence and an exact excerpt")
            for ident in unit["evidence_ids"]:
                evidence = db.execute("SELECT * FROM evidence WHERE id=? AND lead_id=?", (ident, lead["id"])).fetchone()
                if not evidence or clean(unit["excerpt"]) not in clean(evidence["quote"]):
                    raise PipelineError("Claim excerpt is not grounded in this lead's evidence")
                refs.append({"id": ident, "source_url": evidence["source_url"], "quote": evidence["quote"]})
            if text != f'I noticed this on your site: "{unit["excerpt"]}".':
                raise PipelineError("Observation text must contain only the canonical source attribution and excerpt")
        elif unit["evidence_ids"] or unit["excerpt"] is not None:
            raise PipelineError("Evidence annotations belong to observation units")
        if unit["role"] == "proposal" and not re.match(r"^(I|We) (could|would)\b", text):
            raise PipelineError("Proposals must be framed conditionally as I/We could or would")
        if unit["role"] == "question" and not text.endswith("?"):
            raise PipelineError("Questions must end with a question mark")
        claim_map.append({"part": f"unit_{index}", "role": unit["role"], "text": text,
                          "evidence_ids": unit["evidence_ids"], "sources": refs})
    if payload["kind"] == "initial" and not any(offer["deliverable"].casefold() in u["text"].casefold() for u in units if u["role"] == "proposal"):
        raise PipelineError("Proposed idea must name the approved offer deliverable")
    if payload["kind"] == "followup":
        prior = db.execute("SELECT payload FROM email_drafts d JOIN emails e ON d.email_id=e.id WHERE e.lead_id=? AND e.sequence<?",
                           (lead["id"], payload["sequence"])).fetchall()
        previous = {clean(u["text"]).casefold() for row in prior for u in json.loads(row["payload"])["units"]}
        if not any(clean(u["text"]).casefold() not in previous for u in units):
            raise PipelineError("Follow-up must add new content")
        if payload["sequence"] == limits["max_followups"] and not any(u["role"] == "close" for u in units):
            raise PipelineError("Final follow-up must include a polite close")
    body = "\n\n".join(u["text"] for u in units) + "\n\n" + footer
    count = len(body.split())
    if payload["kind"] == "initial" and not 60 <= count <= 110:
        raise PipelineError(f"Initial email must contain 60–110 words including its footer (currently {count})")
    if payload["kind"] == "followup" and count >= 70:
        raise PipelineError(f"Follow-up must stay under 70 words including its footer (currently {count})")
    claim_map.append({"part": "footer", "role": "sender_identity_and_opt_out", "text": footer, "evidence_ids": []})
    return {"subject": payload["subject"], "body": body, "claim_map": claim_map, "word_count": count,
            "g1_fingerprint": approval_fingerprint(db, "lead", lead), "settings_hash": settings_hash(settings)}


def template(db, lead_id, *, kind="initial", sequence=0, final_sequence=3):
    lead = entity(db, "lead", lead_id)
    match = db.execute("SELECT * FROM matches WHERE lead_id=? ORDER BY confidence DESC,id LIMIT 1", (lead_id,)).fetchone()
    if not match:
        raise PipelineError("Lead has no approved offer match")
    offer = next((o for o in load_yaml(ROOT / "workflows/stella-outreach/offers.yaml")["offers"] if o["id"] == match["offer_id"]), None)
    if not offer:
        raise PipelineError("Offer no longer exists")
    def unit(role, text, evidence_ids=None, excerpt=None):
        return {"role": role, "text": text, "evidence_ids": evidence_ids or [], "excerpt": excerpt}
    if kind == "initial":
        evidence = db.execute("SELECT * FROM evidence WHERE lead_id=? ORDER BY id LIMIT 1", (lead_id,)).fetchone()
        if not evidence:
            raise PipelineError("Lead has no evidence for an opening observation")
        excerpt = " ".join(evidence["quote"].split()[:20])
        units = [unit("observation", f'I noticed this on your site: "{excerpt}".', [evidence["id"]], excerpt),
                 unit("proposal", f"I could sketch {offer['deliverable'].lower()} as a starting point, then confirm the inputs and scope with you before proposing any implementation."),
                 unit("question", "Would you like me to send a quick mockup of how this could work?")]
    else:
        texts = {1: ("proposal", "I could send a simple sketch showing proposed inputs and outputs before we discuss implementation scope."),
                 2: ("question", "Would a brief checklist of the inputs needed for a prototype be useful?"),
                 3: ("close", "I'll close this thread here. If a sketch would be useful later, you're welcome to reply.")}
        if sequence not in texts:
            raise PipelineError("Follow-up sequence must be 1–3")
        units = [unit(*texts[3 if sequence == final_sequence else sequence])]
    return {"lead_id": lead_id, "kind": kind, "sequence": sequence, "offer_id": match["offer_id"], "subject": title(lead), "units": units}


def restore_artifacts(db, email_id, home):
    metadata = db.execute("SELECT * FROM email_drafts WHERE email_id=?", (email_id,)).fetchone()
    email = entity(db, "email", email_id)
    if any(not re.fullmatch(r"[A-Za-z0-9_-]+", value) for value in (email_id, email["lead_id"])):
        raise PipelineError("Artefact identifiers must be simple filenames")
    root = private_file(home, f"leads/{email['lead_id']}/outreach/{email_id}")
    root.mkdir(parents=True, exist_ok=True)
    private_file(home, str(root / "email.txt")).write_text(email["subject"] + "\n\n" + email["body"] + "\n", encoding="utf-8")
    private_file(home, str(root / "claim_map.json")).write_text(metadata["claim_map"], encoding="utf-8")
    private_file(home, str(root / "payload.json")).write_text(json.dumps(json.loads(metadata["payload"]), indent=2), encoding="utf-8")
    # Keep the original contract's lead-level map for the initial message.
    if email["kind"] == "initial":
        private_file(home, f"leads/{email['lead_id']}/claim_map.json").write_text(metadata["claim_map"], encoding="utf-8")


def save_draft(db, payload, settings, *, home=None, edit_reason=None, dry_run=False):
    if payload.get("kind") == "reply":
        from core.inbox.responses import save_response
        return save_response(db, payload, settings, home=home, edit_reason=edit_reason, dry_run=dry_run)
    context = __import__("contextlib").nullcontext() if dry_run else transaction(db)
    with context:
        compiled = compile_draft(db, payload, settings)
        lead = entity(db, "lead", payload["lead_id"])
        existing = db.execute("SELECT * FROM emails WHERE lead_id=? AND kind=? AND sequence=?", (lead["id"], payload["kind"], payload["sequence"])).fetchone()
        encoded = json.dumps(payload, sort_keys=True)
        if existing:
            metadata = db.execute("SELECT * FROM email_drafts WHERE email_id=?", (existing["id"],)).fetchone()
            if (metadata and metadata["payload"] == encoded and existing["body"] == compiled["body"]
                    and all(metadata[k] == compiled[k] for k in ("g1_fingerprint", "settings_hash"))):
                result = {"id": existing["id"], "unchanged": True, "status": existing["status"], **compiled}
            else:
                if existing["status"] == "sent":
                    raise PipelineError("Sent messages are immutable; create a later follow-up")
                if not edit_reason or not edit_reason.strip():
                    raise PipelineError("Replacing a draft requires a human edit reason")
                plain(edit_reason, "Edit reason")
                result = {"id": existing["id"], "revision": existing["revision"] + 1, "status": "draft", **compiled}
                if not dry_run:
                    db.execute("INSERT INTO email_edits(email_id,revision,before_payload,after_payload,reason) VALUES(?,?,?,?,?)",
                               (existing["id"], existing["revision"], metadata["payload"] if metadata else json.dumps(dict(existing)), encoded, edit_reason))
                    db.execute("UPDATE emails SET subject=?,body=?,status='draft',revision=revision+1 WHERE id=?", (compiled["subject"], compiled["body"], existing["id"]))
                    db.execute("UPDATE export_items SET status='revoked' WHERE email_id=? AND status='pending'", (existing["id"],))
                    if payload["kind"] == "initial" and lead["status"] == "email_approved":
                        db.execute("UPDATE leads SET status='email_drafted' WHERE id=?", (lead["id"],))
        else:
            if lead["status"] not in {"qualified", "email_drafted", "email_approved", "sent", "followup_1", "followup_2"}:
                raise PipelineError("Lead is not eligible for outreach drafting")
            if payload["kind"] == "initial" and lead["status"] != "qualified":
                raise PipelineError("Initial drafts start from a qualified, G1-approved lead")
            ident = "email-" + hashlib.sha256(f"{lead['id']}:{payload['kind']}:{payload['sequence']}".encode()).hexdigest()[:24]
            result = {"id": ident, "revision": 1, "status": "draft", **compiled}
            if not dry_run:
                db.execute("INSERT INTO emails(id,lead_id,kind,sequence,subject,body) VALUES(?,?,?,?,?,?)",
                           (ident, lead["id"], payload["kind"], payload["sequence"], compiled["subject"], compiled["body"]))
                if payload["kind"] == "initial":
                    _transition(db, lead["id"], "email_drafted")
        if not dry_run and not result.get("unchanged"):
            db.execute("INSERT INTO email_drafts(email_id,payload,claim_map,offer_id,g1_fingerprint,settings_hash) VALUES(?,?,?,?,?,?) "
                       "ON CONFLICT(email_id) DO UPDATE SET payload=excluded.payload,claim_map=excluded.claim_map,offer_id=excluded.offer_id,"
                       "g1_fingerprint=excluded.g1_fingerprint,settings_hash=excluded.settings_hash",
                       (result["id"], encoded, json.dumps(compiled["claim_map"]), payload["offer_id"], compiled["g1_fingerprint"], compiled["settings_hash"]))
            audit(db, "draft_saved", result["id"], {"revision": result["revision"], "edit_reason": edit_reason})
            if payload["kind"] == "followup":
                from core.outreach.delivery import schedule
                schedule(db, settings, lead_id=lead["id"])
    if home and not dry_run:
        restore_artifacts(db, result["id"], home)
    return {**result, "dry_run": dry_run}


def validate_stored(db, email_id, settings=None):
    email = entity(db, "email", email_id)
    metadata = db.execute("SELECT * FROM email_drafts WHERE email_id=?", (email_id,)).fetchone()
    if not metadata:
        raise PipelineError("Email lacks a validated outreach contract; import/review a Phase 3 draft")
    compiled = compile_draft(db, json.loads(metadata["payload"]), settings or current_settings(db))
    if any(compiled[k] != email[k] for k in ("subject", "body")) or json.loads(metadata["claim_map"]) != compiled["claim_map"]:
        raise PipelineError("Draft content or claim map changed; revise and review it again")
    if any(metadata[k] != compiled[k] for k in ("g1_fingerprint", "settings_hash")):
        raise PipelineError("Lead evidence or sender configuration changed; revise and review the draft again")
    return compiled


def review_emails(db, email_id=None, *, limit=20):
    if not 1 <= limit <= 100:
        raise PipelineError("Review limit must be 1–100")
    rows = db.execute("SELECT e.* FROM emails e JOIN email_drafts d ON d.email_id=e.id " +
                      ("WHERE e.id=? AND e.kind!='reply' " if email_id else "WHERE e.kind!='reply' AND e.status IN ('draft','approved','rejected') ") +
                      "ORDER BY e.lead_id,e.sequence LIMIT ?", (email_id, limit) if email_id else (limit,)).fetchall()
    result = []
    for email in rows:
        metadata = db.execute("SELECT * FROM email_drafts WHERE email_id=?", (email["id"],)).fetchone()
        try:
            validate_stored(db, email["id"])
            errors = []
        except PipelineError as exc:
            errors = [str(exc)]
        result.append({**dict(email), "claim_map": json.loads(metadata["claim_map"]), "validation_errors": errors,
                       "g2_approved": not errors and approved(db, "G2", "email", email["id"]),
                       "payload": json.loads(metadata["payload"])})
    return {"emails": result}
