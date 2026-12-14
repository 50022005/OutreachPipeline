from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
import sqlite3

import pytest

from core.orchestrator.config import PipelineError
from core.orchestrator.cli import main
from core.orchestrator.assist import status
from core.orchestrator.workflow import confirm_manual_send, record_approval, suppress
from core.outreach import gmail
from core.outreach.delivery import available_slots, export
from core.outreach.drafts import save_draft
from core.reporting.review import review
from test_outreach import outreach as outreach, draft, ready
from test_inbox import contacted as contacted, mail


NOW = datetime(2030, 1, 7, 12, tzinfo=timezone.utc)
ACCOUNT = "operator@synthetic.test"


def staged(outreach):
    db, paths, _, _ = outreach
    email, _ = ready(outreach)
    item = gmail.prepare(db, paths.home, email["id"], ACCOUNT, now=NOW)
    return email, item


def dispatched(outreach):
    email, item = staged(outreach)
    packet = gmail.begin(outreach[0], item["id"], ACCOUNT, allow_external=True, now=NOW)
    gmail.reported(outreach[0], item["id"], {"id": "synthetic123abc", "thread_id": "synthetic-thread"})
    return email, item, packet


def receipt(packet):
    args = packet["arguments"]
    return {"id": "synthetic123abc", "thread_id": "synthetic-thread", "label_ids": ["SENT"],
            "internal_date": str(int(NOW.timestamp() * 1000)),
            "payload": {"mime_type": "text/plain", "body": {"content": args["payload"]["body"]["content"]},
                        "headers": [{"name": "From", "value": args["from_address"]}, {"name": "To", "value": args["to"]},
                                    {"name": "Subject", "value": args["subject"]},
                                    {"name": "Message-ID", "value": "<synthetic123@example.test>"}]}}


def test_connector_handoff_and_verified_receipt_preserve_human_gates(outreach):
    db, paths, _, _ = outreach
    email, item, packet = dispatched(outreach)
    assert packet["connector_tool"] == "Gmail.send_email"
    assert packet["arguments"]["payload"]["mime_type"] == "text/plain"
    assert db.execute("SELECT status FROM emails WHERE id=?", (email["id"],)).fetchone()[0] == "approved"
    before = db.execute("SELECT COUNT(*) FROM approvals").fetchone()[0]
    result = gmail.complete(db, item["id"], receipt(packet), now=NOW)
    assert result["sent"] and result["finalized"]
    assert db.execute("SELECT status FROM emails WHERE id=?", (email["id"],)).fetchone()[0] == "sent"
    assert db.execute("SELECT COUNT(*) FROM approvals").fetchone()[0] == before
    assert db.execute("SELECT message_id FROM outbound_receipts WHERE email_id=?", (email["id"],)).fetchone()[0] == "<synthetic123@example.test>"
    event = json.loads(db.execute("SELECT details FROM audit_events WHERE action='gmail_send_confirmed'").fetchone()[0])
    assert "connector_note" in event and "human_note" not in event
    assert not db.execute("SELECT 1 FROM audit_events WHERE action='manual_send_confirmed'").fetchone()
    assert gmail.complete(db, item["id"], receipt(packet), now=NOW)["unchanged"]
    with pytest.raises(PipelineError):
        gmail.prepare(db, paths.home, email["id"], ACCOUNT, now=NOW)


def test_missing_g2_and_wrong_account_block_before_dispatch(outreach):
    db, paths, _, _ = outreach
    email, _ = draft(outreach)
    with pytest.raises(PipelineError, match="approved"):
        gmail.prepare(db, paths.home, email["id"], ACCOUNT, now=NOW)
    assert not db.execute("SELECT 1 FROM gmail_sends").fetchone()
    record_approval(db, "G2", "email", email["id"], "approved", "Synthetic human approval")
    with pytest.raises(PipelineError, match="match.*sender"):
        gmail.prepare(db, paths.home, email["id"], "other@synthetic.test", now=NOW)


def test_dispatch_is_single_use_and_blocks_legacy_export_confirmation(outreach):
    db, paths, settings, _ = outreach
    email, item = staged(outreach)
    with pytest.raises(PipelineError, match="allow-external"):
        gmail.begin(db, item["id"], ACCOUNT, now=NOW)
    gmail.begin(db, item["id"], ACCOUNT, allow_external=True, now=NOW)
    for action in (lambda: gmail.begin(db, item["id"], ACCOUNT, allow_external=True, now=NOW),
                   lambda: export(db, settings, paths.home, email_ids=[email["id"]], now=NOW),
                   lambda: confirm_manual_send(db, email["id"], now=NOW, note="Do not double-send")):
        with pytest.raises(PipelineError):
            action()


@pytest.mark.parametrize("change", [
    lambda p: p.update(label_ids=["DRAFT"]),
    lambda p: p["payload"]["body"].update(content="Changed content"),
    lambda p: p["payload"]["headers"][0].update(value="wrong@example.test"),
    lambda p: p["payload"]["headers"][1].update(value="wrong@example.test"),
    lambda p: p["payload"]["headers"][2].update(value="Different subject"),
    lambda p: p["payload"].update(mime_type="text/html"),
    lambda p: p["payload"].update(parts=[{}]),
    lambda p: p["payload"]["headers"].append({"name": "Cc", "value": "extra@example.test"}),
    lambda p: p.update(internal_date="0"),
    lambda p: p.update(label_ids=None),
    lambda p: p.update(payload=None),
    lambda p: p["payload"].update(headers=None),
    lambda p: p.update(thread_id="wrong-thread"),
])
def test_wrong_or_unsent_gmail_proof_cannot_record_delivery(outreach, change):
    db = outreach[0]
    email, item, packet = dispatched(outreach)
    proof = receipt(packet)
    change(proof)
    with pytest.raises(PipelineError):
        gmail.complete(db, item["id"], proof, now=NOW)
    assert gmail.record(db, item["id"])["status"] == "dispatching"
    assert db.execute("SELECT status FROM emails WHERE id=?", (email["id"],)).fetchone()[0] == "approved"


def test_unknown_delivery_never_retries_but_accepts_verified_receipt(outreach):
    db = outreach[0]
    _, item, packet = dispatched(outreach)
    assert not gmail.uncertain(db, item["id"])["retry_allowed"]
    with pytest.raises(PipelineError, match="one-use"):
        gmail.begin(db, item["id"], ACCOUNT, allow_external=True, now=NOW)
    assert gmail.complete(db, item["id"], receipt(packet), now=NOW)["finalized"]


def test_suppression_after_real_send_records_exception_without_overriding_it(outreach):
    db, paths, settings, _ = outreach
    _, item, packet = dispatched(outreach)
    suppress(db, packet["arguments"]["to"], "Synthetic stop request")
    result = gmail.complete(db, item["id"], receipt(packet), now=NOW)
    assert result["sent"] and not result["finalized"]
    assert "suppressed" in result["reconciliation_error"]
    assert available_slots(db, settings, NOW) == 19
    with pytest.raises(PipelineError):
        gmail.prepare(db, paths.home, result["email_id"], ACCOUNT, now=NOW)


def test_superseded_copy_and_new_day_require_new_preflight(outreach):
    db, _, settings, _ = outreach
    email, item = staged(outreach)
    with pytest.raises(PipelineError, match="today"):
        gmail.begin(db, item["id"], ACCOUNT, allow_external=True, now=NOW + timedelta(days=1))
    _, payload = draft(outreach)
    payload = deepcopy(payload)
    payload["units"][1]["text"] = payload["units"][1]["text"].replace("could", "would")
    save_draft(db, payload, settings, home=outreach[1].home, edit_reason="Synthetic reviewed edit")
    with pytest.raises(PipelineError):
        gmail.begin(db, item["id"], ACCOUNT, allow_external=True, now=NOW)


def test_dry_run_and_supervisor_never_write_approvals_or_send(outreach):
    db, paths, _, _ = outreach
    email, _ = draft(outreach)
    count = db.total_changes
    card = review(db, "G2", email["id"])
    assert card["automated_checks_passed"] and not card["can_approve"]
    assert not card["existing_human_approval"] and not card["approval_recorded"]
    assert db.total_changes == count
    record_approval(db, "G2", "email", email["id"], "approved", "Synthetic human approval")
    count = db.total_changes
    gmail.prepare(db, paths.home, email["id"], ACCOUNT, dry_run=True, now=NOW)
    assert db.total_changes == count
    assert not db.execute("SELECT 1 FROM gmail_sends").fetchone()


def test_unknown_sends_keep_a_slot_reserved_across_utc_days(outreach):
    db, _, settings, _ = outreach
    dispatched(outreach)
    assert available_slots(db, settings, NOW + timedelta(days=1)) == 19


def test_new_chat_recovers_unknown_message_id_and_does_not_infer_approval(outreach):
    db, _, settings, _ = outreach
    _, item, _ = dispatched(outreach)
    gmail.uncertain(db, item["id"])
    resumed = status(db, settings)
    row = next(r for r in resumed["pending_gmail_sends"] if r["id"] == item["id"])
    assert row["message_id"] == "synthetic123abc" and row["status"] == "uncertain"
    assert "never call send again" in resumed["gmail_resume_rule"]


def test_gmail_receipts_and_bound_provider_ids_cannot_be_replaced(outreach):
    db = outreach[0]
    _, item, packet = dispatched(outreach)
    with pytest.raises(PipelineError, match="different Gmail result"):
        gmail.reported(db, item["id"], {"id": "different123abc"})
    gmail.complete(db, item["id"], receipt(packet), now=NOW)
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE gmail_sends SET proof='{}' WHERE id=?", (item["id"],))
    db.rollback()
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("DELETE FROM gmail_sends WHERE id=?", (item["id"],))
    db.rollback()


def test_g3_response_uses_exact_plain_text_with_no_automatic_quoting(contacted):
    from core.inbox.ingest import ingest
    db, paths, settings, _, _ = contacted
    result = ingest(db, mail("What inputs would you need?"), settings=settings, home=paths.home)
    selected = result["draft_id"]
    card = review(db, "G3", selected)
    assert card["automated_checks_passed"] and not card["existing_human_approval"]
    record_approval(db, "G3", "email", selected, "approved", "Synthetic human approval of exact response")
    account = settings["contact_email"]
    item = gmail.prepare(db, paths.home, selected, account, now=NOW)
    packet = gmail.begin(db, item["id"], account, allow_external=True, now=NOW)
    assert "reply_message_id" not in packet["arguments"]
    gmail.reported(db, item["id"], {"id": "synthetic123abc", "thread_id": "synthetic-thread"})
    assert gmail.complete(db, item["id"], receipt(packet), now=NOW)["finalized"]


def test_cli_selected_send_result_and_readback_flow(outreach, capsys):
    _, paths, _, _ = outreach
    email, _ = ready(outreach)
    common = ["--home", str(paths.home), "--workspace", str(paths.workspace)]
    assert main([*common, "gmail", "prepare", "--email-id", email["id"], "--account", ACCOUNT]) == 0
    item = json.loads(capsys.readouterr().out)
    assert main([*common, "gmail", "begin", "--send-id", item["id"], "--account", ACCOUNT, "--allow-external"]) == 0
    packet = json.loads(capsys.readouterr().out)
    capture = paths.home / "synthetic-result.json"
    capture.write_text(json.dumps({"id": "synthetic123abc", "thread_id": "synthetic-thread"}), encoding="utf-8")
    assert main([*common, "gmail", "reported", "--send-id", item["id"], "--input", str(capture)]) == 0
    capsys.readouterr()
    proof = receipt(packet)
    proof["internal_date"] = str(int(datetime.now(timezone.utc).timestamp() * 1000))
    capture.write_text(json.dumps(proof), encoding="utf-8")
    assert main([*common, "gmail", "complete", "--send-id", item["id"], "--input", str(capture)]) == 0
    assert json.loads(capsys.readouterr().out)["finalized"]


def test_gmail_allows_repeated_delivery_headers_without_weakening_content_match(outreach):
    db = outreach[0]
    _, item, packet = dispatched(outreach)
    proof = receipt(packet)
    proof["payload"]["headers"] += [{"name": "Received", "value": "Synthetic hop 1"},
                                      {"name": "Received", "value": "Synthetic hop 2"}]
    assert gmail.complete(db, item["id"], proof, now=NOW)["finalized"]


def test_gmail_seals_reply_destination_to_approved_sender(outreach):
    db = outreach[0]
    _, item, packet = dispatched(outreach)
    assert packet["arguments"]["reply_to"] == ACCOUNT
    proof = receipt(packet)
    proof["payload"]["headers"].append({"name": "Reply-To", "value": "other@example.test"})
    with pytest.raises(PipelineError, match="Reply-To"):
        gmail.complete(db, item["id"], proof, now=NOW)
