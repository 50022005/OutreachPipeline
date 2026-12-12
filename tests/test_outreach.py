from copy import deepcopy
import csv
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3

import pytest
import yaml

from core.orchestrator.cli import main
from core.orchestrator.config import ROOT, PipelineError
from core.orchestrator.database import connect, transaction
from core.orchestrator.workflow import approved, confirm_manual_send, record_approval, suppress
from core.outreach.delivery import csv_bytes, export, schedule
from core.outreach.drafts import compile_draft, review_emails, save_draft, template, restore_artifacts
from core.research.leads import scout, qualify


@pytest.fixture
def outreach(db, paths):
    settings = yaml.safe_load((ROOT / "config/stella.yaml").read_text())
    settings.update(sender="Test Operator", agency="Synthetic Agency", contact_email="operator@synthetic.test",
                    postal_address="1 Example Street, Example City, United States")
    (paths.home / "config").mkdir()
    (paths.home / "config/stella.yaml").write_text(yaml.safe_dump(settings))
    fixture = json.loads((ROOT / "agents/qualifier/evals/cases.json").read_text())["base"]
    offers = yaml.safe_load((ROOT / "workflows/stella-outreach/offers.yaml").read_text(encoding="utf-8"))
    ident = scout(db, fixture["bundle"], settings)["results"][0]["id"]
    qualify(db, {ident: fixture["assessment"]}, settings, offers)
    record_approval(db, "G1", "lead", ident, "approved", "Human reviewed synthetic evidence")
    return db, paths, settings, ident


def draft(outreach, *, sequence=0):
    db, paths, settings, ident = outreach
    payload = template(db, ident, kind="initial" if sequence == 0 else "followup", sequence=sequence)
    result = save_draft(db, payload, settings, home=paths.home)
    return result, payload


def ready(outreach, *, sequence=0):
    db, paths, settings, ident = outreach
    result, payload = draft(outreach, sequence=sequence)
    record_approval(db, "G2", "email", result["id"], "approved", "Human reviewed synthetic copy")
    return result, payload


def test_template_has_claim_map_footer_and_word_limit(outreach):
    db, paths, settings, ident = outreach
    result, payload = draft(outreach)
    assert 60 <= result["word_count"] <= 110
    assert settings["postal_address"] in result["body"] and "unsubscribe" in result["body"]
    assert result["claim_map"][1]["sources"][0]["id"] == payload["units"][0]["evidence_ids"][0]
    assert not approved(db, "G2", "email", result["id"])
    assert (paths.home / "leads" / ident / "claim_map.json").is_file()
    assert review_emails(db)["emails"][0]["payload"] == payload


def test_restore_cannot_write_through_artifact_symlink(outreach):
    db, paths, _, ident = outreach
    result, _ = draft(outreach)
    sentinel = paths.home / "sentinel.txt"
    sentinel.write_text("Synthetic untouched content", encoding="utf-8")
    email = paths.home / "leads" / ident / "outreach" / result["id"] / "email.txt"
    email.unlink()
    try:
        email.symlink_to(sentinel)
    except OSError:
        pytest.skip("Creating symlinks requires Windows developer mode or privilege")
    with pytest.raises(PipelineError, match="Linked"):
        restore_artifacts(db, result["id"], paths.home)
    assert sentinel.read_text(encoding="utf-8") == "Synthetic untouched content"


def test_drafting_requires_current_g1(outreach):
    db, paths, settings, ident = outreach
    record_approval(db, "G1", "lead", ident, "rejected", "Human rejected lead")
    with pytest.raises(PipelineError, match="G1"):
        draft(outreach)
    assert db.execute("SELECT COUNT(*) FROM emails").fetchone()[0] == 0


@pytest.mark.parametrize("change,reason", [
    (lambda p: p["units"][0].update(evidence_ids=[]), "needs evidence"),
    (lambda p: p["units"][0].update(excerpt="A fabricated observation"), "not grounded"),
    (lambda p: p["units"][0].update(evidence_ids=["other-lead-evidence"]), "not grounded"),
    (lambda p: p["units"][0].update(text="I invented a problem"), "canonical"),
    (lambda p: p.update(body="Unmapped extra body"), "schema"),
    (lambda p: p.update(subject="Revenue is falling"), "non-factual subject"),
    (lambda p: p["units"][1].update(text="We guarantee a 50 percent improvement"), "guarantee"),
    (lambda p: p["units"][1].update(text="<img src='tracking.test'>"), "HTML"),
    (lambda p: p["units"][2].update(text="Would you book a call for a prototype?"), "high-commitment"),
    (lambda p: p.update(offer_id="unsupported"), "offer match"),
])
def test_unsupported_or_unmapped_copy_rejected(outreach, change, reason):
    db, paths, settings, ident = outreach
    payload = template(db, ident)
    change(payload)
    with pytest.raises(PipelineError, match=reason):
        save_draft(db, payload, settings)
    assert db.execute("SELECT COUNT(*) FROM emails").fetchone()[0] == 0


def test_missing_identity_blocks_drafting(outreach):
    db, paths, settings, ident = outreach
    settings["postal_address"] = None
    with pytest.raises(PipelineError, match="postal_address"):
        save_draft(db, template(db, ident), settings)


def test_dry_run_does_not_persist_draft_or_artifacts(outreach):
    db, paths, settings, ident = outreach
    before = paths.db.read_bytes()
    result = save_draft(db, template(db, ident), settings, home=paths.home, dry_run=True)
    assert result["dry_run"] and paths.db.read_bytes() == before
    assert not (paths.home / "leads").exists()


def test_repeated_draft_recovers_artifacts_without_undoing_rejection(outreach):
    db, paths, settings, ident = outreach
    result, payload = draft(outreach)
    record_approval(db, "G2", "email", result["id"], "rejected", "Human declined copy")
    path = paths.home / "leads" / ident / "claim_map.json"
    path.unlink()
    assert save_draft(db, payload, settings, home=paths.home)["unchanged"]
    assert path.exists()
    assert db.execute("SELECT status FROM emails").fetchone()[0] == "rejected"
    assert db.execute("SELECT COUNT(*) FROM emails").fetchone()[0] == 1


def test_edit_revokes_g2_export_and_stores_human_reason(outreach):
    db, paths, settings, ident = outreach
    result, payload = ready(outreach)
    first = export(db, settings, paths.home)
    payload["units"][1]["text"] += " I would keep this small."
    with pytest.raises(PipelineError, match="human edit reason"):
        save_draft(db, payload, settings)
    edited = save_draft(db, payload, settings, edit_reason="Use a narrower proposal")
    assert edited["revision"] == 2 and not approved(db, "G2", "email", result["id"])
    assert db.execute("SELECT status FROM export_items").fetchone()[0] == "revoked"
    assert db.execute("SELECT reason FROM email_edits").fetchone()[0] == "Use a narrower proposal"
    assert db.execute("SELECT status FROM leads").fetchone()[0] == "email_drafted"
    with pytest.raises(PipelineError, match="approved"):
        export(db, settings, paths.home, email_ids=[result["id"]])
    record_approval(db, "G2", "email", result["id"], "approved", "Human reviewed revised copy")
    assert export(db, settings, paths.home)["batch_id"] != first["batch_id"]
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        db.execute("DELETE FROM email_edits")
    db.rollback()


def test_sender_config_changes_require_revision_and_review(outreach):
    db, paths, settings, ident = outreach
    result, payload = ready(outreach)
    settings["postal_address"] = "2 Example Street, Example City, United States"
    (paths.home / "config/stella.yaml").write_text(yaml.safe_dump(settings))
    assert not review_emails(db)["emails"][0]["g2_approved"]
    with pytest.raises(PipelineError, match="changed"):
        export(db, settings, paths.home, email_ids=[result["id"]])
    save_draft(db, payload, settings, edit_reason="Updated sender address")
    record_approval(db, "G2", "email", result["id"], "approved", "Human reviewed new footer")
    assert export(db, settings, paths.home)["emails"] == 1


def test_claim_map_tampering_cannot_be_approved(outreach):
    db, paths, settings, ident = outreach
    result, payload = draft(outreach)
    with transaction(db):
        db.execute("UPDATE email_drafts SET claim_map='[]'")
    with pytest.raises(PipelineError, match="claim map changed"):
        record_approval(db, "G2", "email", result["id"], "approved", "Human review")


def test_export_is_private_idempotent_and_does_not_mark_sent(outreach):
    db, paths, settings, ident = outreach
    result, payload = ready(outreach)
    first = export(db, settings, paths.home)
    content = Path(first["path"]).read_bytes()
    row = list(csv.DictReader(content.decode().splitlines(keepends=True)))[0]
    assert row["body"] == result["body"] and row["to"] == "hello@example.test"
    assert not first["sent"] and db.execute("SELECT sent_at FROM emails").fetchone()[0] is None
    assert export(db, settings, paths.home)["emails"] == 0
    assert export(db, settings, paths.home, email_ids=[result["id"]])["batch_id"] == first["batch_id"]
    Path(first["path"]).unlink()
    assert Path(export(db, settings, paths.home, email_ids=[result["id"]])["path"]).read_bytes() == content
    assert db.execute("SELECT COUNT(*) FROM export_batches").fetchone()[0] == 1


def test_suppression_revokes_export_and_blocks_confirmation(outreach):
    db, paths, settings, ident = outreach
    result, payload = ready(outreach)
    export(db, settings, paths.home)
    suppress(db, "example.test", "Stop emailing")
    assert db.execute("SELECT status FROM export_items").fetchone()[0] == "revoked"
    with pytest.raises(PipelineError, match="suppressed"):
        confirm_manual_send(db, result["id"], note="Human sent manually")


def test_rejection_withdraws_export_then_reapproval_can_export_again(outreach):
    db, paths, settings, ident = outreach
    result, payload = ready(outreach)
    first = export(db, settings, paths.home)
    record_approval(db, "G2", "email", result["id"], "rejected", "Withdraw pending export")
    record_approval(db, "G2", "email", result["id"], "approved", "Reviewed again")
    second = export(db, settings, paths.home)
    assert first["batch_id"] != second["batch_id"]
    assert db.execute("SELECT COUNT(*) FROM export_items").fetchone()[0] == 2


def test_manual_confirmation_requires_note_and_current_export(outreach):
    db, paths, settings, ident = outreach
    result, payload = ready(outreach)
    with pytest.raises(PipelineError, match="confirmation note"):
        confirm_manual_send(db, result["id"])
    with pytest.raises(PipelineError, match="CSV export"):
        confirm_manual_send(db, result["id"], note="Human sent manually")
    export(db, settings, paths.home)
    confirm_manual_send(db, result["id"], note="Human sent the reviewed message manually")
    assert db.execute("SELECT status FROM leads").fetchone()[0] == "sent"
    assert db.execute("SELECT status FROM export_items").fetchone()[0] == "confirmed"
    payload["units"][1]["text"] += " I would keep it simple."
    with pytest.raises(PipelineError, match="immutable"):
        save_draft(db, payload, settings, edit_reason="Should not edit sent copy")


def test_followups_use_actual_send_times_and_pause_on_replies(outreach):
    db, paths, settings, ident = outreach
    initial, payload = ready(outreach)
    follows = [ready(outreach, sequence=n)[0] for n in (1, 2, 3)]
    assert all(r["scheduled_at"] is None for r in db.execute("SELECT scheduled_at FROM emails"))
    now = datetime.now(timezone.utc)
    export(db, settings, paths.home, now=now)
    confirm_manual_send(db, initial["id"], now=now, note="Human confirmed initial send")
    assert db.execute("SELECT scheduled_at FROM emails WHERE id=?", (follows[0]["id"],)).fetchone()[0] == (now + timedelta(days=4)).isoformat()
    result = schedule(db, settings)
    assert next(r for r in result["followups"] if r["id"] == follows[0]["id"])["scheduled_at"] == (now + timedelta(days=4)).isoformat()
    with pytest.raises(PipelineError, match="not due"):
        export(db, settings, paths.home, email_ids=[follows[0]["id"]], now=now + timedelta(days=3))
    late = now + timedelta(days=7)
    export(db, settings, paths.home, email_ids=[follows[0]["id"]], now=late)
    confirm_manual_send(db, follows[0]["id"], now=late, note="Human confirmed delayed follow-up")
    result = schedule(db, settings)
    assert next(r for r in result["followups"] if r["id"] == follows[1]["id"])["scheduled_at"] == (late + timedelta(days=4)).isoformat()
    with transaction(db):
        db.execute("INSERT INTO replies(id,lead_id,raw_body) VALUES('reply',?,'A real reply not classified yet')", (ident,))
    result = schedule(db, settings)
    assert all(r["scheduled_at"] is None for r in result["followups"])
    with pytest.raises(PipelineError, match="reply"):
        export(db, settings, paths.home, email_ids=[follows[1]["id"]], now=late + timedelta(days=4))


@pytest.mark.parametrize("key,value", [("max_new_per_day", 21), ("max_followups", 4), ("followup_spacing_days", 3)])
def test_caps_cannot_be_raised(outreach, key, value):
    db, paths, settings, ident = outreach
    settings[key] = value
    with pytest.raises(PipelineError):
        save_draft(db, template(db, ident), settings)


def test_export_dry_run_does_not_create_files_or_reservations(outreach):
    db, paths, settings, ident = outreach
    ready(outreach)
    before = paths.db.read_bytes()
    result = export(db, settings, paths.home, dry_run=True)
    assert result["emails"] == 1 and paths.db.read_bytes() == before
    assert not (paths.home / "exports").exists()


def test_csv_formula_is_rejected_without_rewriting_approved_content():
    with pytest.raises(PipelineError, match="formula"):
        csv_bytes([{"id": "email-id", "to": "hello@example.test", "subject": "=bad()", "body": "Approved body"}])


def test_cli_draft_review_export_and_confirmation(outreach, tmp_path, capsys):
    db, paths, settings, ident = outreach
    common = ["--home", str(paths.home), "--workspace", str(paths.workspace)]
    assert main(common + ["draft", "--lead-id", ident, "--followups"]) == 0
    drafts = json.loads(capsys.readouterr().out)["drafts"]
    assert len(drafts) == 4
    initial = next(row for row in drafts if row["claim_map"][1]["role"] == "observation")
    assert main(common + ["review", "emails", "--email-id", initial["id"], "--decision", "approved", "--note", "Human reviewed all copy"]) == 0
    capsys.readouterr()
    assert main(common + ["send", "--export", "--email-id", initial["id"], "--dry-run"]) == 0
    assert json.loads(capsys.readouterr().out)["dry_run"]
    assert main(common + ["send", "--email-id", initial["id"]]) == 0
    assert not json.loads(capsys.readouterr().out)["sent"]
    assert main(common + ["send", "--confirm-sent", initial["id"], "--note", "Human already sent manually"]) == 0
    assert json.loads(capsys.readouterr().out)["manual_send_confirmed"]


def add_ready_lead(outreach, number):
    db, paths, settings, original_id = outreach
    fixture = json.loads((ROOT / "agents/qualifier/evals/cases.json").read_text())["base"]
    fixture = json.loads(json.dumps(fixture).replace("example.test", f"example{number}.test"))
    offers = yaml.safe_load((ROOT / "workflows/stella-outreach/offers.yaml").read_text(encoding="utf-8"))
    ident = scout(db, fixture["bundle"], settings)["results"][0]["id"]
    qualify(db, {ident: fixture["assessment"]}, settings, offers)
    record_approval(db, "G1", "lead", ident, "approved", "Human reviewed synthetic lead")
    result = save_draft(db, template(db, ident), settings)
    record_approval(db, "G2", "email", result["id"], "approved", "Human reviewed synthetic message")
    return result["id"]


def test_export_reservations_enforce_configured_daily_cap(outreach):
    db, paths, settings, ident = outreach
    settings["max_new_per_day"] = 1
    (paths.home / "config/stella.yaml").write_text(yaml.safe_dump(settings))
    first, payload = ready(outreach)
    second = add_ready_lead(outreach, 2)
    now = datetime.now(timezone.utc)
    assert export(db, settings, paths.home, email_ids=[first["id"]], now=now)["emails"] == 1
    with pytest.raises(PipelineError, match="cap"):
        export(db, settings, paths.home, email_ids=[second], now=now)
    # A new UTC day has new capacity, but confirmations still count pending
    # exports plus actual sends on that day, including old exported messages.
    tomorrow = now + timedelta(days=1)
    export(db, settings, paths.home, email_ids=[second], now=tomorrow)
    with pytest.raises(PipelineError, match="cap"):
        export(db, settings, paths.home, email_ids=[first["id"]], now=tomorrow)
    with pytest.raises(PipelineError, match="cap"):
        confirm_manual_send(db, first["id"], now=tomorrow, note="Human confirmation")
    confirm_manual_send(db, second, now=tomorrow, note="Human confirmed the current day's send")
    assert db.execute("SELECT COUNT(*) FROM emails WHERE status='sent'").fetchone()[0] == 1


def test_simultaneous_exports_cannot_reserve_the_same_daily_capacity(outreach):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    db, paths, settings, ident = outreach
    settings["max_new_per_day"] = 1
    (paths.home / "config/stella.yaml").write_text(yaml.safe_dump(settings))
    first, payload = ready(outreach)
    second = add_ready_lead(outreach, 2)
    barrier = Barrier(2)
    def attempt(email_id):
        with connect(paths.db) as connection:
            barrier.wait(timeout=5)
            try:
                export(connection, settings, paths.home, email_ids=[email_id])
                return "exported"
            except PipelineError:
                return "blocked"
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(attempt, [first["id"], second]))
    assert sorted(results) == ["blocked", "exported"]
    assert db.execute("SELECT COUNT(*) FROM export_items WHERE status='pending'").fetchone()[0] == 1


def test_cli_edit_file_requires_reason_and_returns_to_review(outreach, tmp_path, capsys):
    db, paths, settings, ident = outreach
    result, payload = ready(outreach)
    payload["units"][1]["text"] += " I would start with a sketch."
    edit = tmp_path / "edit.json"
    edit.write_text(json.dumps(payload))
    common = ["--home", str(paths.home), "--workspace", str(paths.workspace)]
    command = common + ["review", "emails", "--email-id", result["id"], "--edit-file", str(edit)]
    assert main(command) == 2
    capsys.readouterr()
    assert main(command + ["--note", "Clarify the next step"]) == 0
    review = json.loads(capsys.readouterr().out)["emails"][0]
    assert not review["g2_approved"] and review["revision"] == 2


def test_final_followup_respects_lower_configured_cap(outreach):
    db, paths, settings, ident = outreach
    settings["max_followups"] = 1
    payload = template(db, ident, kind="followup", sequence=1, final_sequence=1)
    assert any(u["role"] == "close" for u in payload["units"])
    assert compile_draft(db, payload, settings)["word_count"] < 70


def test_stage_contract_eval_cases_cover_writer():
    from core.outreach.evals import evaluate
    cases = evaluate()
    assert len(cases) == 5 and all(case["passed"] for case in cases)


def test_reissuing_an_old_export_reserves_current_day_capacity(outreach):
    db, paths, settings, ident = outreach
    settings["max_new_per_day"] = 1
    (paths.home / "config/stella.yaml").write_text(yaml.safe_dump(settings))
    initial, payload = ready(outreach)
    now = datetime.now(timezone.utc)
    first = export(db, settings, paths.home, now=now)
    tomorrow = now + timedelta(days=1)
    assert export(db, settings, paths.home, email_ids=[initial["id"]], now=tomorrow)["batch_id"] == first["batch_id"]
    assert db.execute("SELECT reserved_day FROM export_items").fetchone()[0] == tomorrow.date().isoformat()
