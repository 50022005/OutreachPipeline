from copy import deepcopy
import hashlib
import json
import re

from core.orchestrator.config import PipelineError
from core.orchestrator.database import transaction
from core.orchestrator.workflow import approval_fingerprint, approved, audit, entity, is_suppressed, require_approval
from core.outreach.contracts import DRAFT, identity, plain, policy, validate
from core.outreach.drafts import restore_artifacts, settings_hash
from core.research.pages import clean
from core.inbox.triage import RESPONDABLE


RESPONSE = deepcopy(DRAFT)
RESPONSE["properties"]["kind"] = {"const": "reply"}
RESPONSE["properties"]["sequence"] = {"type": "integer", "minimum": 1, "maximum": 100000}
RESPONSE["properties"]["reply_id"] = {"type": "string", "minLength": 1}
RESPONSE["required"].append("reply_id")


def context(db, reply_id):
    reply = db.execute("SELECT * FROM replies WHERE id=?", (reply_id,)).fetchone()
    captured = db.execute("SELECT * FROM inbox_messages WHERE reply_id=? AND disposition='linked'", (reply_id,)).fetchone()
    if not reply or not captured:
        raise PipelineError("Reply is not a correlated captured message")
    lead = entity(db, "lead", reply["lead_id"])
    if is_suppressed(db, lead) or reply["classification"] not in RESPONDABLE:
        raise PipelineError("Only non-suppressed interested/question/wrong-person replies can receive a response")
    latest = db.execute("SELECT id FROM replies WHERE lead_id=? AND (classification IS NULL OR classification NOT IN ('out_of_office','auto_reply')) ORDER BY rowid DESC LIMIT 1", (lead["id"],)).fetchone()
    if not latest or latest["id"] != reply_id:
        raise PipelineError("A newer real reply requires fresh G3 review")
    message = json.loads(captured["normalized"])
    semantic = {k: v for k, v in message.items() if k not in {"content_hash", "raw_hash"}}
    current_hash = hashlib.sha256(json.dumps(semantic, sort_keys=True).encode()).hexdigest()
    if (current_hash != captured["content_hash"] or current_hash != message["content_hash"]
            or reply["raw_body"] != message["body"] or message["from"] != [lead["contact_email"].casefold()]):
        raise PipelineError("Captured reply content or sender changed; recapture and review it")
    return reply, lead, message


def subject(message):
    value = re.sub(r"^(?:re:\s*)+", "", message["subject"], flags=re.I).strip() or "Your message"
    return "Re: " + value[:140]


def compile_response(db, payload, settings):
    validate(payload, RESPONSE)
    policy(settings)
    footer = identity(settings)
    reply, lead, message = context(db, payload["reply_id"])
    require_approval(db, "G1", "lead", lead["id"])
    if payload["lead_id"] != lead["id"] or payload["subject"] != subject(message):
        raise PipelineError("Response must target the captured reply's lead and subject")
    if not db.execute("SELECT 1 FROM matches WHERE lead_id=? AND offer_id=?", (lead["id"], payload["offer_id"])).fetchone():
        raise PipelineError("Response must stay within the lead's approved offer match")
    mapping = [{"part": "subject", "role": "thread_subject", "text": payload["subject"], "evidence_ids": [], "reply_id": reply["id"]}]
    plain(payload["subject"], "Reply subject")
    for number, unit in enumerate(payload["units"]):
        text = plain(unit["text"], "Reply unit")
        if text != unit["text"]:
            raise PipelineError("Reply units cannot contain surrounding whitespace")
        if re.search(r"\bguaranteed?\b|[$£€]\s*\d|\b(?:USD|GBP|CAD|AUD)\s*\d", text, re.I) and unit["role"] != "observation":
            raise PipelineError("Do not invent guarantees or quote prices before approved scope/quote review")
        refs = []
        if unit["role"] == "observation":
            if not unit["evidence_ids"] or not unit["excerpt"] or text != f'I noticed this on your site: "{unit["excerpt"]}".':
                raise PipelineError("Reply observations require canonical attribution and evidence")
            for ident in unit["evidence_ids"]:
                evidence = db.execute("SELECT * FROM evidence WHERE id=? AND lead_id=?", (ident, lead["id"])).fetchone()
                if not evidence or clean(unit["excerpt"]) not in clean(evidence["quote"]):
                    raise PipelineError("Reply observation is not grounded in this lead's evidence")
                refs.append({"id": ident, "source_url": evidence["source_url"], "quote": evidence["quote"]})
        elif unit["evidence_ids"] or unit["excerpt"] is not None:
            raise PipelineError("Reply evidence annotations belong to observation units")
        if unit["role"] == "proposal" and not re.match(r"^(I|We) (could|would)\b", text):
            raise PipelineError("Reply proposals must remain conditional")
        if unit["role"] == "question" and not text.endswith("?"):
            raise PipelineError("Reply questions must end with a question mark")
        mapping.append({"part": f"unit_{number}", "role": unit["role"], "text": text, "evidence_ids": unit["evidence_ids"], "sources": refs})
    body = "\n\n".join(u["text"] for u in payload["units"]) + "\n\n" + footer
    if len(body.split()) > 200:
        raise PipelineError("Reply draft must stay within 200 words including footer")
    mapping.append({"part": "footer", "role": "sender_identity_and_opt_out", "text": footer, "evidence_ids": []})
    return {"subject": payload["subject"], "body": body, "claim_map": mapping, "word_count": len(body.split()),
            "g1_fingerprint": approval_fingerprint(db, "lead", lead), "settings_hash": settings_hash(settings)}


def response_template(db, reply_id):
    reply, lead, message = context(db, reply_id)
    match = db.execute("SELECT offer_id FROM matches WHERE lead_id=? ORDER BY confidence DESC,id LIMIT 1", (lead["id"],)).fetchone()
    if not match:
        raise PipelineError("Lead has no offer match")
    existing = db.execute("SELECT e.sequence FROM reply_drafts d JOIN emails e ON e.id=d.email_id WHERE d.reply_id=?", (reply_id,)).fetchone()
    sequence = existing["sequence"] if existing else db.execute("SELECT COALESCE(MAX(sequence),0)+1 FROM emails WHERE lead_id=? AND kind='reply'", (lead["id"],)).fetchone()[0]
    def unit(role, text):
        return {"role": role, "text": text, "evidence_ids": [], "excerpt": None}
    if reply["classification"] == "interested":
        units = [unit("close", "Thanks for your interest."),
                 unit("proposal", "I could send a short discovery questionnaire so we can agree on a useful starting point before proposing any implementation."),
                 unit("question", "Which task would you like to improve first, and what tools or data would it involve?")]
    elif reply["classification"] == "wrong_person":
        units = [unit("close", "Thanks for letting me know."),
                 unit("question", "Could you point me to the business contact or team that handles this work?"),
                 unit("close", "I will only use contact information published by your company.")]
    else:
        units = [unit("close", "Thanks for your question."),
                 unit("proposal", "I would like to confirm the scope and inputs before suggesting a price, timeline, or implementation details."),
                 unit("question", "What is the main outcome you want, and which tools or data would it involve?")]
    return {"lead_id": lead["id"], "reply_id": reply_id, "kind": "reply", "sequence": sequence,
            "offer_id": match["offer_id"], "subject": subject(message), "units": units}


def save_response(db, payload, settings, *, home=None, edit_reason=None, dry_run=False):
    manager = __import__("contextlib").nullcontext() if dry_run else transaction(db)
    with manager:
        compiled = compile_response(db, payload, settings)
        mapping = db.execute("SELECT email_id FROM reply_drafts WHERE reply_id=?", (payload["reply_id"],)).fetchone()
        encoded = json.dumps(payload, sort_keys=True)
        if mapping:
            email = entity(db, "email", mapping["email_id"])
            if payload["sequence"] != email["sequence"]:
                raise PipelineError("Reply sequence cannot be changed by editing")
            old = db.execute("SELECT * FROM email_drafts WHERE email_id=?", (email["id"],)).fetchone()
            unchanged = old["payload"] == encoded and email["body"] == compiled["body"] and all(old[k] == compiled[k] for k in ("g1_fingerprint", "settings_hash"))
            if not unchanged and email["status"] == "sent":
                raise PipelineError("Sent replies are immutable")
            if not unchanged:
                plain(edit_reason, "Human reply edit reason")
            ident, revision = email["id"], email["revision"] + int(not unchanged)
            if not dry_run and not unchanged:
                db.execute("INSERT INTO email_edits(email_id,revision,before_payload,after_payload,reason) VALUES(?,?,?,?,?)", (ident, email["revision"], old["payload"], encoded, edit_reason))
                db.execute("UPDATE emails SET subject=?,body=?,status='draft',revision=? WHERE id=?", (compiled["subject"], compiled["body"], revision, ident))
                db.execute("UPDATE export_items SET status='revoked' WHERE email_id=? AND status='pending'", (ident,))
        else:
            expected = db.execute("SELECT COALESCE(MAX(sequence),0)+1 FROM emails WHERE lead_id=? AND kind='reply'", (payload["lead_id"],)).fetchone()[0]
            if payload["sequence"] != expected:
                raise PipelineError("Reply sequence changed; regenerate the draft")
            ident = "email-" + hashlib.sha256((payload["reply_id"] + ":response").encode()).hexdigest()[:24]
            revision, unchanged = 1, False
            if not dry_run:
                db.execute("INSERT INTO emails(id,lead_id,kind,sequence,subject,body) VALUES(?,?,'reply',?,?,?)", (ident, payload["lead_id"], expected, compiled["subject"], compiled["body"]))
                db.execute("INSERT INTO reply_drafts(reply_id,email_id) VALUES(?,?)", (payload["reply_id"], ident))
        if not dry_run and not unchanged:
            db.execute("INSERT INTO email_drafts(email_id,payload,claim_map,offer_id,g1_fingerprint,settings_hash) VALUES(?,?,?,?,?,?) "
                       "ON CONFLICT(email_id) DO UPDATE SET payload=excluded.payload,claim_map=excluded.claim_map,offer_id=excluded.offer_id,g1_fingerprint=excluded.g1_fingerprint,settings_hash=excluded.settings_hash",
                       (ident, encoded, json.dumps(compiled["claim_map"]), payload["offer_id"], compiled["g1_fingerprint"], compiled["settings_hash"]))
            audit(db, "response_drafted", ident, {"reply_id": payload["reply_id"], "revision": revision, "human_edit_reason": edit_reason})
    if home and not dry_run:
        restore_artifacts(db, ident, home)
    return {"id": ident, "revision": revision, "unchanged": unchanged, "dry_run": dry_run, **compiled}


def review_responses(db, *, reply_id=None, email_id=None, limit=20):
    from core.outreach.drafts import validate_stored
    if not 1 <= limit <= 100:
        raise PipelineError("Reply review limit must be 1–100")
    where, params = ("WHERE d.reply_id=?", [reply_id]) if reply_id else (("WHERE d.email_id=?", [email_id]) if email_id else ("", []))
    rows = db.execute("SELECT e.*,d.reply_id FROM reply_drafts d JOIN emails e ON e.id=d.email_id " + where + " ORDER BY e.rowid DESC LIMIT ?", [*params, limit]).fetchall()
    output = []
    for email in rows:
        metadata = db.execute("SELECT * FROM email_drafts WHERE email_id=?", (email["id"],)).fetchone()
        source = db.execute("SELECT * FROM replies WHERE id=?", (email["reply_id"],)).fetchone()
        try:
            validate_stored(db, email["id"])
            errors = []
        except PipelineError as exc:
            errors = [str(exc)]
        output.append({"email": dict(email), "incoming": dict(source), "payload": json.loads(metadata["payload"]),
                       "claim_map": json.loads(metadata["claim_map"]), "validation_errors": errors,
                       "g3_approved": not errors and approved(db, "G3", "email", email["id"])})
    return {"responses": output}
