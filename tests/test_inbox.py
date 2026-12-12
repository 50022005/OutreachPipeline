from copy import deepcopy
from email.message import EmailMessage
from email import policy
import json
from pathlib import Path
import sqlite3

import pytest
import yaml

from core.orchestrator.cli import main
from core.orchestrator.config import ROOT, PipelineError
from core.orchestrator.database import transaction
from core.orchestrator.workflow import approved, confirm_manual_send, record_approval
from core.outreach.delivery import export, schedule
from core.outreach.drafts import save_draft, template
from core.inbox.ingest import ingest, import_maildir, list_replies, triage_reply
from core.inbox.parsing import normalize
from core.inbox.responses import response_template, review_responses, save_response
from core.inbox.triage import classify
from core.research.leads import qualify, scout


@pytest.fixture
def contacted(db, paths):
    settings = yaml.safe_load((ROOT / "config/stella.yaml").read_text())
    settings.update(json.loads((ROOT / "agents/outreach_writer/evals/cases.json").read_text())["sender"])
    (paths.home / "config").mkdir()
    (paths.home / "config/stella.yaml").write_text(yaml.safe_dump(settings))
    fixture = json.loads((ROOT / "agents/qualifier/evals/cases.json").read_text())["base"]
    offers = yaml.safe_load((ROOT / "workflows/stella-outreach/offers.yaml").read_text(encoding="utf-8"))
    ident = scout(db, fixture["bundle"], settings)["results"][0]["id"]
    qualify(db, {ident: fixture["assessment"]}, settings, offers)
    record_approval(db, "G1", "lead", ident, "approved", "Synthetic human review")
    initial = save_draft(db, template(db, ident), settings)
    record_approval(db, "G2", "email", initial["id"], "approved", "Synthetic copy review")
    export(db, settings, paths.home)
    confirm_manual_send(db, initial["id"], note="Synthetic manual send", message_id="<outgoing-1@synthetic.test>")
    return db, paths, settings, ident, initial["id"]


def mail(body, *, sender="hello@example.test", ident="<incoming-1@example.test>", headers=None, subject="Re: An idea", html=False):
    msg = EmailMessage(policy=policy.SMTP)
    msg["From"] = sender
    msg["To"] = "operator@synthetic.test"
    msg["Subject"] = subject
    if ident:
        msg["Message-ID"] = ident
    msg["In-Reply-To"] = "<outgoing-1@synthetic.test>"
    for key, value in (headers or {}).items():
        msg[key] = value
    msg.set_content(body, subtype="html" if html else "plain")
    return msg.as_bytes()


def bounce(*, action="failed", status="5.1.1", recipient="hello@example.test"):
    return (f"From: postmaster@mailer.test\r\nTo: operator@synthetic.test\r\nMessage-ID: <bounce-1@mailer.test>\r\n"
            f"Subject: Delivery report\r\nMIME-Version: 1.0\r\nContent-Type: multipart/report; report-type=delivery-status; boundary=report\r\n\r\n"
            f"--report\r\nContent-Type: text/plain\r\n\r\nDelivery notification.\r\n"
            f"--report\r\nContent-Type: message/delivery-status\r\n\r\nReporting-MTA: dns; mailer.test\r\n\r\n"
            f"Final-Recipient: rfc822; {recipient}\r\nAction: {action}\r\nStatus: {status}\r\n\r\n--report--\r\n").encode()


@pytest.mark.parametrize("body,expected", [
    ("Yes, please send a mockup.", "interested"), ("What inputs would you need?", "question"),
    ("I'm the wrong person for this.", "wrong_person"), ("Please stop emailing me.", "unsubscribe"),
    ("Unsubscribe.", "unsubscribe"), ("Not interested, thanks.", "not_interested"),
    ("This is spam. I'm reporting this as spam.", "spam_complaint"), ("Maybe some other time.", "unknown")])
def test_conservative_reply_classes(body, expected):
    assert classify(normalize(mail(body)))[0] == expected


def test_interest_links_thread_and_creates_unapproved_g3_draft(contacted):
    db, paths, settings, ident, initial = contacted
    result = ingest(db, mail("Yes, please send a mockup."), settings=settings, home=paths.home)
    assert result["classification"] == "interested" and "Message-ID" in result["correlation"]
    assert db.execute("SELECT status FROM leads").fetchone()[0] == "interested"
    response = review_responses(db)["responses"][0]
    assert not response["g3_approved"] and response["email"]["kind"] == "reply"
    assert settings["postal_address"] in response["email"]["body"]
    with pytest.raises(PipelineError, match="G3"):
        record_approval(db, "G2", "email", result["draft_id"], "approved", "Wrong gate")
    with pytest.raises(PipelineError, match="approved"):
        export(db, settings, paths.home, email_ids=[result["draft_id"]])


def test_g3_review_exports_thread_headers_and_confirms_without_rewinding_lead(contacted):
    db, paths, settings, ident, initial = contacted
    result = ingest(db, mail("What inputs would you need?"), settings=settings)
    record_approval(db, "G3", "email", result["draft_id"], "approved", "Human reviewed reply and question")
    output = export(db, settings, paths.home, email_ids=[result["draft_id"]])
    import csv
    with Path(output["path"]).open(newline="", encoding="utf-8") as file:
        row = next(csv.DictReader(file))
    assert row["in_reply_to"] == "<incoming-1@example.test>"
    assert "<incoming-1@example.test>" in row["references"]
    confirm_manual_send(db, result["draft_id"], note="Synthetic manual reply", message_id="<outgoing-2@synthetic.test>")
    assert db.execute("SELECT status FROM leads").fetchone()[0] == "question"
    assert db.execute("SELECT COUNT(*) FROM outbound_receipts").fetchone()[0] == 2


@pytest.mark.parametrize("body", ["Stop emailing me.", "Not interested.", "This is spam."])
def test_negative_replies_suppress_and_revoke_before_draft_creation(contacted, body):
    db, paths, settings, ident, initial = contacted
    follow = save_draft(db, template(db, ident, kind="followup", sequence=1), settings)
    record_approval(db, "G2", "email", follow["id"], "approved", "Synthetic review")
    result = ingest(db, mail(body), settings={**settings, "postal_address": None})
    assert "draft_id" not in result
    assert db.execute("SELECT status FROM leads").fetchone()[0] == "suppressed"
    assert db.execute("SELECT COUNT(*) FROM suppression").fetchone()[0] == 1
    with pytest.raises(PipelineError, match="suppressed"):
        export(db, settings, paths.home, email_ids=[follow["id"]])


def test_negative_message_cannot_be_reclassified_to_interest(contacted):
    db, paths, settings, ident, initial = contacted
    result = ingest(db, mail("Unsubscribe."), settings=settings)
    with pytest.raises(PipelineError, match="cannot be downgraded"):
        triage_reply(db, result["reply_id"], "interested", "Pretend it was positive")


def test_auto_replies_do_not_advance_funnel_or_trigger_a_response(contacted):
    db, paths, settings, ident, initial = contacted
    for number, (body, subject) in enumerate([("I am out of office until next week.", "Out of office"), ("Your request has been received.", "Ticket created")]):
        result = ingest(db, mail(body, ident=f"<auto{number}@example.test>", headers={"Auto-Submitted": "auto-replied"}, subject=subject), settings=settings)
        assert result["classification"] in {"out_of_office", "auto_reply"} and "draft_id" not in result
    assert db.execute("SELECT status FROM leads").fetchone()[0] == "sent"
    follow = save_draft(db, template(db, ident, kind="followup", sequence=1), settings)
    assert db.execute("SELECT scheduled_at FROM emails WHERE id=?", (follow["id"],)).fetchone()[0] is not None


@pytest.mark.parametrize("body", ["Unsubscribe.", "Please stop emailing me now.", "Not interested, thank you."])
def test_explicit_optout_is_not_hidden_by_auto_submitted_header(contacted, body):
    db, paths, settings, ident, initial = contacted
    result = ingest(db, mail(body, headers={"Auto-Submitted": "auto-replied"}), settings=settings)
    assert result["classification"] in {"unsubscribe", "not_interested"}
    assert db.execute("SELECT status FROM leads").fetchone()[0] == "suppressed"


@pytest.mark.parametrize("html", [False, True])
def test_quoted_optout_footer_is_not_treated_as_current_request(contacted, html):
    db, paths, settings, ident, initial = contacted
    body = ("<p>What inputs would you need?</p><blockquote>Not interested? Reply unsubscribe and I won't contact you again.</blockquote>" if html
            else "What inputs would you need?\n\nOn Thursday, Test Operator wrote:\n> Not interested? Reply unsubscribe and I won't contact you again.")
    result = ingest(db, mail(body, html=html), settings=settings)
    assert result["classification"] == "question"
    assert db.execute("SELECT COUNT(*) FROM suppression").fetchone()[0] == 0


def test_forwarded_attachment_is_not_used_as_current_text(contacted):
    db, paths, settings, ident, initial = contacted
    msg = EmailMessage(policy=policy.SMTP)
    msg["From"], msg["To"], msg["Subject"], msg["Message-ID"] = "hello@example.test", "operator@synthetic.test", "Question", "<forward@example.test>"
    msg.set_content("What inputs would you need?")
    original = EmailMessage()
    original.set_content("Unsubscribe immediately.")
    msg.add_attachment(original)
    result = ingest(db, msg.as_bytes(), settings=settings)
    assert result["classification"] == "question"


def test_hard_bounce_suppresses_but_soft_bounce_only_pauses(contacted):
    db, paths, settings, ident, initial = contacted
    result = ingest(db, bounce(action="delayed", status="4.2.0"), settings=settings)
    assert result["classification"] == "soft_bounce"
    assert db.execute("SELECT COUNT(*) FROM suppression").fetchone()[0] == 0
    # Different message ID for a later permanent notification.
    result = ingest(db, bounce().replace(b"bounce-1@", b"bounce-2@"), settings=settings)
    assert result["classification"] == "hard_bounce"
    assert db.execute("SELECT status FROM leads").fetchone()[0] == "suppressed"


def test_unknown_bounce_recipient_is_not_created_or_suppressed(contacted):
    db, paths, settings, ident, initial = contacted
    result = ingest(db, bounce(recipient="unknown@other.test"), settings=settings)
    assert result["disposition"] == "quarantined"
    assert db.execute("SELECT COUNT(*) FROM leads").fetchone()[0] == 1
    assert db.execute("SELECT COUNT(*) FROM suppression").fetchone()[0] == 0


@pytest.mark.parametrize("sender,headers", [("unknown@other.test", {}), ("hello@example.test", {"Authentication-Results": "mx.test; dmarc=fail"})])
def test_unknown_or_failed_auth_sender_is_quarantined(contacted, sender, headers):
    db, paths, settings, ident, initial = contacted
    result = ingest(db, mail("Yes, please.", sender=sender, headers=headers), settings=settings)
    assert result["disposition"] == "quarantined" and result["reply_id"] is None
    assert db.execute("SELECT COUNT(*) FROM replies").fetchone()[0] == 0


def test_idempotence_and_message_id_collision_preserve_original(contacted):
    db, paths, settings, ident, initial = contacted
    raw = mail("What inputs would you need?")
    original = ingest(db, raw, settings=settings)
    assert ingest(db, raw, settings=settings)["duplicate"]
    second = ingest(db, mail("Yes, please send a mockup."), settings=settings)
    assert second["disposition"] == "quarantined"
    assert db.execute("SELECT COUNT(*) FROM replies").fetchone()[0] == 1
    assert db.execute("SELECT classification FROM replies").fetchone()[0] == "question"
    assert db.execute("SELECT COUNT(*) FROM reply_drafts").fetchone()[0] == 1


def test_stop_request_with_reused_message_id_still_suppresses(contacted):
    db, paths, settings, ident, initial = contacted
    ingest(db, mail("What inputs would you need?"), settings=settings)
    result = ingest(db, mail("Unsubscribe."), settings=settings)
    assert result["safety_suppressed"] == ["hello@example.test"]
    assert db.execute("SELECT status FROM leads").fetchone()[0] == "suppressed"


def test_new_real_reply_invalidates_old_g3_and_export(contacted):
    db, paths, settings, ident, initial = contacted
    first = ingest(db, mail("Yes, please send a mockup."), settings=settings)
    record_approval(db, "G3", "email", first["draft_id"], "approved", "Human review")
    export(db, settings, paths.home, email_ids=[first["draft_id"]])
    second = ingest(db, mail("What inputs would you need?", ident="<incoming-2@example.test>"), settings=settings)
    assert not approved(db, "G3", "email", first["draft_id"])
    assert second["draft_id"] != first["draft_id"]
    assert db.execute("SELECT status FROM export_items WHERE email_id=?", (first["draft_id"],)).fetchone()[0] == "revoked"
    with pytest.raises(PipelineError, match="newer"):
        record_approval(db, "G3", "email", first["draft_id"], "approved", "Try stale response")


def test_reply_edits_need_human_reason_and_revoke_g3(contacted):
    db, paths, settings, ident, initial = contacted
    result = ingest(db, mail("Yes, please send a mockup."), settings=settings)
    record_approval(db, "G3", "email", result["draft_id"], "approved", "Human review")
    payload = response_template(db, result["reply_id"])
    payload["units"][1]["text"] += " I would keep the first step small."
    with pytest.raises(PipelineError, match="edit reason"):
        save_response(db, payload, settings)
    revised = save_response(db, payload, settings, edit_reason="Narrow the next step")
    assert revised["revision"] == 2 and not approved(db, "G3", "email", result["draft_id"])


def test_ambiguous_reply_stays_pending_until_human_triage(contacted):
    db, paths, settings, ident, initial = contacted
    result = ingest(db, mail("Maybe some other time."), settings=settings)
    assert result["classification"] == "unknown" and "draft_id" not in result
    assert db.execute("SELECT classification FROM replies").fetchone()[0] is None
    triage_reply(db, result["reply_id"], "interested", "Human confirmed intent from context")
    assert save_response(db, response_template(db, result["reply_id"]), settings)["id"]


def test_missing_sender_config_does_not_undo_inbox_capture_or_suppression(contacted):
    db, paths, settings, ident, initial = contacted
    result = ingest(db, mail("What inputs would you need?"), settings={**settings, "postal_address": None})
    assert result["draft_error"] and db.execute("SELECT COUNT(*) FROM replies").fetchone()[0] == 1


def test_import_dry_run_is_read_only(contacted):
    db, paths, settings, ident, initial = contacted
    before = paths.db.read_bytes()
    result = ingest(db, mail("Unsubscribe."), settings=settings, home=paths.home, dry_run=True)
    assert result["classification"] == "unsubscribe" and paths.db.read_bytes() == before
    assert not (paths.home / "inbox").exists()


def test_maildir_read_does_not_rename_or_mark_messages(contacted, tmp_path):
    db, paths, settings, ident, initial = contacted
    root = tmp_path / "maildir"
    for name in ("cur", "new", "tmp"):
        (root / name).mkdir(parents=True)
    path = root / "new/message-1"
    raw = mail("What inputs would you need?")
    path.write_bytes(raw)
    assert len(import_maildir(db, root, settings=settings)) == 1
    assert path.read_bytes() == raw and list((root / "cur").iterdir()) == []


def test_cli_import_g3_review_and_manual_export(contacted, tmp_path, capsys):
    db, paths, settings, ident, initial = contacted
    path = tmp_path / "message.eml"
    path.write_bytes(mail("Yes, please send a mockup."))
    common = ["--home", str(paths.home), "--workspace", str(paths.workspace)]
    assert main(common + ["replies", "--import", str(path)]) == 0
    result = json.loads(capsys.readouterr().out)["messages"][0]
    assert main(common + ["review", "replies", "--reply-id", result["reply_id"], "--decision", "approved", "--note", "Human checked reply against incoming message"]) == 0
    assert json.loads(capsys.readouterr().out)["responses"][0]["g3_approved"]
    assert main(common + ["send", "--export", "--email-id", result["draft_id"]]) == 0
    assert not json.loads(capsys.readouterr().out)["sent"]


def inbox_config():
    return {"enabled": True, "host": "imap.synthetic.test", "port": 993, "username": "operator@synthetic.test",
            "mailbox": "INBOX", "password_key": "PIPELINE_IMAP_PASSWORD", "max_messages": 50, "timeout_seconds": 15}


class FakeIMAP:
    def __init__(self, messages, *, validity=b"500", failure_uid=None, size_override=None):
        self.messages = messages
        self.validity = validity
        self.failure_uid = failure_uid
        self.size_override = size_override
        self.calls = []

    def login(self, username, password):
        assert password == "fixture-only-password"
        self.calls.append(("login", username))
        return "OK", []

    def select(self, mailbox, readonly=False):
        self.calls.append(("select", mailbox, readonly))
        assert readonly
        return "OK", [str(len(self.messages)).encode()]

    def response(self, code):
        assert code == "UIDVALIDITY"
        return code, [self.validity]

    def uid(self, command, *args):
        self.calls.append((command, *args))
        if command == "search":
            return "OK", [b" ".join(str(k).encode() for k in self.messages)]
        assert command == "fetch"
        uid, request = int(args[0]), args[1]
        if uid == self.failure_uid:
            import imaplib
            raise imaplib.IMAP4.error("Server error echoing fixture-only-password")
        if request == "(RFC822.SIZE)":
            size = self.size_override if self.size_override is not None else len(self.messages[uid])
            return "OK", [f"{uid} (UID {uid} RFC822.SIZE {size})".encode()]
        assert request == "(BODY.PEEK[])"
        return "OK", [(f"{uid} (BODY[]".encode(), self.messages[uid]), b")"]

    def logout(self):
        self.calls.append(("logout",))
        return "BYE", []


def fake_factory(client):
    def factory(host, port, *, ssl_context, timeout):
        import ssl
        assert host == "imap.synthetic.test" and port == 993
        assert ssl_context.check_hostname and ssl_context.verify_mode == ssl.CERT_REQUIRED
        return client
    return factory


def test_imap_poll_is_read_only_uid_based_and_idempotent(contacted):
    from core.inbox.polling import poll
    db, paths, settings, ident, initial = contacted
    (paths.home / ".env").write_text('PIPELINE_IMAP_PASSWORD="fixture-only-password"\n')
    client = FakeIMAP({1: mail("Your ticket was received.", headers={"Auto-Submitted": "auto-generated"})})
    first = poll(db, paths, inbox_config(), settings, allow_external=True, factory=fake_factory(client))
    assert first["processed"] == 1 and first["read_only"]
    second = poll(db, paths, inbox_config(), settings, allow_external=True, factory=fake_factory(client))
    assert second["processed"] == 0
    assert db.execute("SELECT COUNT(*) FROM replies").fetchone()[0] == 1
    assert ("select", "INBOX", True) in client.calls and ("fetch", "1", "(BODY.PEEK[])") in client.calls
    assert all(c[0] not in {"store", "expunge", "append", "copy"} for c in client.calls)


def test_imap_dry_run_and_optin_do_not_read_secrets_or_connect(contacted, monkeypatch):
    import core.inbox.polling as polling
    db, paths, settings, ident, initial = contacted
    def forbidden(*args, **kwargs):
        pytest.fail("Credentials/network touched without explicit polling")
    monkeypatch.setattr(polling, "read_secret", forbidden)
    assert polling.poll(db, paths, {}, settings, dry_run=True, factory=forbidden)["credentials_read"] is False
    with pytest.raises(PipelineError, match="allow-external"):
        polling.poll(db, paths, inbox_config(), settings, factory=forbidden)
    with pytest.raises(PipelineError, match="Enable and configure"):
        polling.poll(db, paths, {}, settings, allow_external=True, factory=forbidden)


def test_imap_partial_failure_keeps_checkpoint_and_redacts_server_error(contacted):
    from core.inbox.polling import poll
    db, paths, settings, ident, initial = contacted
    (paths.home / ".env").write_text("PIPELINE_IMAP_PASSWORD=fixture-only-password\n")
    messages = {1: mail("Received.", headers={"Auto-Submitted": "auto-generated"}),
                2: mail("Received again.", ident="<second@example.test>", headers={"Auto-Submitted": "auto-generated"})}
    client = FakeIMAP(messages, failure_uid=2)
    with pytest.raises(PipelineError) as error:
        poll(db, paths, inbox_config(), settings, allow_external=True, factory=fake_factory(client))
    assert "fixture-only-password" not in str(error.value)
    assert db.execute("SELECT last_uid FROM inbox_checkpoints").fetchone()[0] == 1
    assert client.calls[-1] == ("logout",)
    result = poll(db, paths, inbox_config(), settings, allow_external=True, factory=fake_factory(FakeIMAP(messages)))
    assert result["processed"] == 1
    assert db.execute("SELECT COUNT(*) FROM replies").fetchone()[0] == 2


def test_imap_uidvalidity_reset_replays_without_duplicate_messages(contacted):
    from core.inbox.polling import poll
    db, paths, settings, ident, initial = contacted
    (paths.home / ".env").write_text("PIPELINE_IMAP_PASSWORD=fixture-only-password\n")
    messages = {1: mail("Received.", headers={"Auto-Submitted": "auto-generated"})}
    poll(db, paths, inbox_config(), settings, allow_external=True, factory=fake_factory(FakeIMAP(messages)))
    result = poll(db, paths, inbox_config(), settings, allow_external=True, factory=fake_factory(FakeIMAP(messages, validity=b"501")))
    assert result["messages"][0]["duplicate"]
    assert db.execute("SELECT COUNT(*) FROM replies").fetchone()[0] == 1
    assert db.execute("SELECT uidvalidity FROM inbox_checkpoints").fetchone()[0] == "501"


def test_imap_oversized_message_is_recorded_without_body_fetch(contacted):
    from core.inbox.polling import poll
    db, paths, settings, ident, initial = contacted
    (paths.home / ".env").write_text("PIPELINE_IMAP_PASSWORD=fixture-only-password\n")
    client = FakeIMAP({1: b"large"}, size_override=2_000_001)
    result = poll(db, paths, inbox_config(), settings, allow_external=True, factory=fake_factory(client))
    assert result["messages"][0]["disposition"] == "quarantined"
    assert not any("BODY.PEEK" in str(call) for call in client.calls)
    assert list_replies(db)["skipped"]


def test_malformed_senders_and_secret_files_are_not_used(contacted, tmp_path):
    db, paths, settings, ident, initial = contacted
    raw = mail("Yes, please.").replace(b"From: hello@example.test\r\n", b"From: hello@example.test\r\nFrom: other@other.test\r\n")
    assert ingest(db, raw, settings=settings)["disposition"] == "quarantined"
    from core.inbox.ingest import import_file
    secret = tmp_path / ".env"
    secret.write_text("not a message")
    with pytest.raises(PipelineError, match=".eml"):
        import_file(db, secret)


def test_same_known_contact_on_multiple_leads_can_still_opt_out(contacted):
    db, paths, settings, ident, initial = contacted
    with transaction(db):
        db.execute("INSERT INTO leads(id,company,domain,contact_email,status) VALUES('other-lead','Other synthetic company','other.test','hello@example.test','sent')")
        db.execute("INSERT INTO emails(id,lead_id,kind,subject,body,status,sent_at) VALUES('other-sent','other-lead','initial','Example','Example','sent','2026-12-01T00:00:00+00:00')")
    raw = mail("Unsubscribe.").replace(b"In-Reply-To: <outgoing-1@synthetic.test>\r\n", b"")
    result = ingest(db, raw, settings=settings)
    assert result["disposition"] == "quarantined"
    assert result["safety_suppressed"] == ["hello@example.test"]
    assert all(row[0] == "suppressed" for row in db.execute("SELECT status FROM leads"))


def test_structured_abuse_report_suppresses_known_recipient(contacted):
    db, paths, settings, ident, initial = contacted
    raw = (b"From: abuse@mailer.test\r\nTo: operator@synthetic.test\r\nMessage-ID: <complaint@mailer.test>\r\n"
           b"MIME-Version: 1.0\r\nContent-Type: multipart/report; report-type=feedback-report; boundary=report\r\n\r\n"
           b"--report\r\nContent-Type: text/plain\r\n\r\nAbuse report.\r\n"
           b"--report\r\nContent-Type: message/feedback-report\r\n\r\nFeedback-Type: abuse\r\nOriginal-Rcpt-To: rfc822; hello@example.test\r\n\r\n--report--\r\n")
    result = ingest(db, raw, settings=settings)
    assert result["classification"] == "spam_complaint"
    assert db.execute("SELECT status FROM leads").fetchone()[0] == "suppressed"


def test_reply_payload_cannot_target_another_incoming_message(contacted):
    db, paths, settings, ident, initial = contacted
    result = ingest(db, mail("What inputs would you need?"), settings=settings)
    payload = response_template(db, result["reply_id"])
    payload["lead_id"] = "other-lead"
    with pytest.raises(PipelineError, match="target"):
        save_response(db, payload, settings)


def test_model_triage_stays_blocked_before_staging_inputs(contacted):
    from core.inbox.runner import run_triage
    db, paths, settings, ident, initial = contacted
    result = ingest(db, mail("Maybe later."), settings=settings)
    with pytest.raises(PipelineError, match="proposed"):
        run_triage(db, paths, result["reply_id"], {}, {}, allow_external=True)
    assert not (paths.home / "inputs").exists()


def test_maildir_pagination_advances_past_already_processed_files(contacted, tmp_path):
    db, paths, settings, ident, initial = contacted
    root = tmp_path / "maildir"
    for name in ("cur", "new"):
        (root / name).mkdir(parents=True)
    (root / "new/one").write_bytes(mail("What inputs would you need?"))
    (root / "new/two").write_bytes(mail("Yes, please send a mockup.", ident="<incoming-2@example.test>"))
    first = import_maildir(db, root, limit=1, settings=settings)[0]
    second = import_maildir(db, root, limit=1, settings=settings)[0]
    assert first["reply_id"] != second["reply_id"]
    assert import_maildir(db, root, limit=1, settings=settings) == []


def test_oversized_maildir_entry_does_not_starve_later_messages(contacted, tmp_path):
    db, paths, settings, ident, initial = contacted
    root = tmp_path / "maildir"
    for name in ("cur", "new"):
        (root / name).mkdir(parents=True)
    (root / "new/one-large").write_bytes(b"x" * 2_000_001)
    (root / "new/two-valid").write_bytes(mail("What inputs would you need?"))
    assert import_maildir(db, root, limit=1, settings=settings)[0]["disposition"] == "quarantined"
    assert import_maildir(db, root, limit=1, settings=settings)[0]["classification"] == "question"
    assert list_replies(db)["messages"][1]["message"]["metadata_only"]


def test_standard_bounce_recipient_angle_brackets_are_supported(contacted):
    db, paths, settings, ident, initial = contacted
    result = ingest(db, bounce(recipient="<hello@example.test>"), settings=settings)
    assert result["classification"] == "hard_bounce"


def test_triage_eval_contract_cases_pass_without_mailbox_access():
    from core.inbox.evals import evaluate
    cases = evaluate()
    assert len(cases) == 5 and all(case["passed"] for case in cases)


def test_returned_message_attachment_cannot_supply_an_unrelated_bounce(contacted):
    db, paths, settings, ident, initial = contacted
    inner = bounce().replace(b"boundary=report", b"boundary=inner").replace(b"--report", b"--inner")
    outer = bounce(recipient="unknown@other.test")
    raw = outer.replace(b"--report--\r\n", b"--report\r\nContent-Type: message/rfc822\r\n\r\n" + inner + b"\r\n--report--\r\n")
    result = ingest(db, raw, settings=settings)
    assert result["disposition"] == "quarantined"
    assert db.execute("SELECT COUNT(*) FROM suppression").fetchone()[0] == 0
