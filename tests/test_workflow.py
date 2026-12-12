from datetime import datetime, timedelta, timezone
import sqlite3

import pytest

from core.orchestrator.config import PipelineError
from core.orchestrator.database import transaction
from core.orchestrator.workflow import (approved, confirm_manual_send, create_lead, record_approval,
                                       sendable, suppress, transition)


def qualified(db, ident="lead", domain="example.com"):
    create_lead(db, ident, "Example", f"https://{domain}", f"hello@{domain}")
    with transaction(db):
        db.execute("UPDATE leads SET contact_source_url=? WHERE id=?", (f"https://{domain}/contact", ident))
        db.execute("INSERT INTO evidence(id,lead_id,claim,source_url,quote) VALUES(?,?,?,?,?)", (ident + "-e", ident, "Manual reporting", f"https://{domain}/careers", "We compile reports manually"))
        db.execute("INSERT INTO matches(id,lead_id,offer_id,problem_summary,confidence) VALUES(?,?,?,?,?)", (ident + "-m", ident, "dashboard", "Manual reporting", .8))
    transition(db, ident, "researched")
    transition(db, ident, "qualified")


def drafted(db, ident="lead", domain="example.com"):
    qualified(db, ident, domain)
    record_approval(db, "G1", "lead", ident, "approved", "Human reviewed evidence")
    with transaction(db):
        db.execute("INSERT INTO emails(id,lead_id,kind,subject,body) VALUES(?,?,'initial','Reporting','A concrete, evidence-backed idea')", (ident + "-email", ident))
    transition(db, ident, "email_drafted")


def ready(db, ident="lead", domain="example.com"):
    drafted(db, ident, domain)
    record_approval(db, "G2", "email", ident + "-email", "approved", "Human reviewed copy")
    transition(db, ident, "email_approved")


def test_leads_are_idempotent_and_domain_deduplicated(db):
    assert create_lead(db, "a", "Example", "https://www.example.com/") == "a"
    assert create_lead(db, "b", "Example again", "https://example.com/about") == "a"
    assert db.execute("SELECT COUNT(*) FROM leads").fetchone()[0] == 1


@pytest.mark.parametrize("target", ["qualified", "email_drafted", "sent", "building", "delivered", "closed_won"])
def test_no_skipping_states(db, target):
    create_lead(db, "lead", "Example", "https://example.com")
    with pytest.raises(PipelineError, match="Illegal"):
        transition(db, "lead", target)


def test_qualification_requires_evidence_and_contact(db):
    create_lead(db, "lead", "Example", "https://example.com")
    transition(db, "lead", "researched")
    with pytest.raises(PipelineError, match="Qualification"):
        transition(db, "lead", "qualified")


def test_g1_required_for_drafting(db):
    qualified(db)
    with pytest.raises(PipelineError, match="G1"):
        transition(db, "lead", "email_drafted")


def test_unapproved_email_never_sendable(db):
    drafted(db)
    with pytest.raises(PipelineError, match="approved"):
        sendable(db, "lead-email")


@pytest.mark.parametrize("field,value", [("body", "Changed after approval"), ("subject", "New subject")])
def test_content_edits_invalidate_approval_without_revision_bump(db, field, value):
    ready(db)
    with transaction(db):
        db.execute(f"UPDATE emails SET {field}=? WHERE id='lead-email'", (value,))
    with pytest.raises(PipelineError, match="G2"):
        confirm_manual_send(db, "lead-email")
    assert db.execute("SELECT sent_at FROM emails").fetchone()[0] is None


def test_later_rejection_revokes_approval(db):
    ready(db)
    record_approval(db, "G2", "email", "lead-email", "rejected", "Human rejected on second review")
    assert not approved(db, "G2", "email", "lead-email")


@pytest.mark.parametrize("contact", ["HELLO@EXAMPLE.COM", "example.com"])
def test_suppression_blocks_previously_approved_messages(db, contact):
    ready(db)
    suppress(db, contact, "Stop emailing me")
    with pytest.raises(PipelineError, match="suppressed"):
        confirm_manual_send(db, "lead-email")
    assert db.execute("SELECT status FROM leads").fetchone()[0] == "suppressed"
    with pytest.raises(sqlite3.IntegrityError, match="permanent"):
        db.execute("DELETE FROM suppression")
    db.rollback()


def test_preexisting_suppression_blocks_new_lead(db):
    suppress(db, "example.com", "Hard bounce")
    create_lead(db, "lead", "Example", "https://example.com", "hello@example.com")
    assert db.execute("SELECT status FROM leads").fetchone()[0] == "suppressed"


def test_send_transition_cannot_bypass_sender(db):
    ready(db)
    with pytest.raises(PipelineError, match="sender service"):
        transition(db, "lead", "sent")


def test_g3_cannot_be_replaced_by_g2(db):
    drafted(db)
    with transaction(db):
        db.execute("INSERT INTO emails(id,lead_id,kind,subject,body) VALUES('reply','lead','reply','Re: hello','Answer')")
    with pytest.raises(PipelineError, match="G3"):
        record_approval(db, "G2", "email", "reply", "approved", "Human reviewed")
    record_approval(db, "G3", "email", "reply", "approved", "Human reviewed")
    assert approved(db, "G3", "email", "reply")


def test_send_once_and_followup_spacing(db):
    ready(db)
    now = datetime(2026, 12, 1, 10, tzinfo=timezone.utc)
    confirm_manual_send(db, "lead-email", now=now)
    with pytest.raises(PipelineError):
        confirm_manual_send(db, "lead-email", now=now)
    with transaction(db):
        db.execute("INSERT INTO emails(id,lead_id,kind,sequence,subject,body) VALUES('followup','lead','followup',1,'One more idea','Useful detail')")
    record_approval(db, "G2", "email", "followup", "approved", "Human reviewed followup")
    with pytest.raises(PipelineError, match="four days"):
        confirm_manual_send(db, "followup", now=now + timedelta(days=3))
    confirm_manual_send(db, "followup", now=now + timedelta(days=4))
    assert db.execute("SELECT status FROM leads").fetchone()[0] == "followup_1"


def test_twenty_new_email_daily_cap(db):
    now = datetime(2026, 12, 1, 10, tzinfo=timezone.utc)
    for number in range(21):
        ident = f"lead{number}"
        ready(db, ident, f"example{number}.com")
        if number < 20:
            confirm_manual_send(db, ident + "-email", now=now)
        else:
            with pytest.raises(PipelineError, match="Daily cap"):
                confirm_manual_send(db, ident + "-email", now=now)
    assert db.execute("SELECT COUNT(*) FROM emails WHERE status='sent'").fetchone()[0] == 20


def test_delivery_requires_qa_and_g5(db, paths):
    (paths.home / "spec").mkdir()
    (paths.home / "spec/scope.md").write_text("Approved scope")
    (paths.home / "qa.md").write_text("Acceptance criteria passed")
    create_lead(db, "lead", "Example", "https://example.com")
    with transaction(db):
        db.execute("UPDATE leads SET status='qa_passed' WHERE id='lead'")
        db.execute("INSERT INTO specs(id,lead_id,version,path) VALUES('spec','lead',1,'spec/')")
        db.execute("INSERT INTO builds(id,lead_id,spec_id,repo_path) VALUES('build','lead','spec','separate-repo/')")
        db.execute("INSERT INTO qa_reports(id,build_id,round,passed,report_path) VALUES('qa','build',1,1,'qa.md')")
    record_approval(db, "G4", "spec", "spec", "approved", "Human approved scope and quote")
    with pytest.raises(PipelineError, match="G5"):
        transition(db, "lead", "delivered")
    record_approval(db, "G5", "build", "build", "approved", "Human tried product and reviewed QA")
    transition(db, "lead", "delivered")


def test_evidence_edits_invalidate_g1(db):
    ready(db)
    with transaction(db):
        db.execute("UPDATE evidence SET quote='Changed source observation'")
    with pytest.raises(PipelineError, match="G1"):
        sendable(db, "lead-email")


def test_spec_file_edits_invalidate_g4(db, paths):
    create_lead(db, "lead", "Example", "https://example.com")
    scope = paths.home / "scope.md"
    scope.write_text("Original scope")
    with transaction(db):
        db.execute("INSERT INTO specs(id,lead_id,version,path) VALUES('spec','lead',1,'scope.md')")
    record_approval(db, "G4", "spec", "spec", "approved", "Human reviewed scope and quote")
    assert approved(db, "G4", "spec", "spec")
    scope.write_text("Expanded unapproved scope")
    assert not approved(db, "G4", "spec", "spec")


def test_no_audit_or_approval_rewriting(db):
    ready(db)
    for sql in ("DELETE FROM audit_events", "UPDATE audit_events SET action='fake'", "DELETE FROM approvals"):
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            db.execute(sql)
        db.rollback()


@pytest.mark.parametrize("target", ["not_interested", "unsubscribe", "spam_complaint"])
def test_negative_reply_suppresses_immediately(db, target):
    ready(db)
    confirm_manual_send(db, "lead-email")
    transition(db, "lead", "replied")
    transition(db, "lead", target)
    assert db.execute("SELECT status FROM leads").fetchone()[0] == "suppressed"
