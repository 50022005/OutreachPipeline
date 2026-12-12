from copy import deepcopy
from email.message import EmailMessage
import json
from pathlib import Path
import sqlite3

import pytest
import yaml

from core.orchestrator.cli import main
from core.orchestrator.config import ROOT, PipelineError
from core.orchestrator.database import transaction
from core.orchestrator.workflow import approved, confirm_manual_send, record_approval, suppress, transition
from core.outreach.delivery import export
from core.outreach.drafts import save_draft, template as email_template
from core.inbox.ingest import ingest
from core.research.leads import qualify, scout
from core.solution.handoff import accept, confirm_quoted, export_quote, validate_acceptance
from core.solution.service import review, save, template, validate_current


def incoming(text, ident="<scope@example.test>"):
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = "hello@example.test", "operator@synthetic.test", "Project discovery"
    msg["Message-ID"] = ident
    msg["In-Reply-To"] = "<initial@synthetic.test>"
    msg.set_content(text)
    return msg.as_bytes()


@pytest.fixture
def interested(db, paths):
    settings = yaml.safe_load((ROOT / "config/stella.yaml").read_text())
    settings.update(json.loads((ROOT / "agents/outreach_writer/evals/cases.json").read_text())["sender"])
    (paths.home / "config").mkdir()
    (paths.home / "config/stella.yaml").write_text(yaml.safe_dump(settings))
    pricing = yaml.safe_load((ROOT / "config/solution.yaml").read_text())
    pricing.update(hourly_rate_cents=5000, daily_capacity_hours=4)
    pricing["offer_ranges"]["dashboard"] = {"min_cents": 30000, "max_cents": 100000}
    (paths.home / "config/solution.yaml").write_text(yaml.safe_dump(pricing))
    base = json.loads((ROOT / "agents/qualifier/evals/cases.json").read_text())["base"]
    lead = scout(db, base["bundle"], settings)["results"][0]["id"]
    qualify(db, {lead: base["assessment"]}, settings, yaml.safe_load((ROOT / "workflows/stella-outreach/offers.yaml").read_text(encoding="utf-8")))
    record_approval(db, "G1", "lead", lead, "approved", "Synthetic reviewed lead")
    first = save_draft(db, email_template(db, lead), settings)
    record_approval(db, "G2", "email", first["id"], "approved", "Synthetic reviewed copy")
    export(db, settings, paths.home)
    confirm_manual_send(db, first["id"], note="Synthetic manual send", message_id="<initial@synthetic.test>")
    ingest(db, incoming("Yes, please send a mockup.", "<interest@example.test>"), settings=settings)
    details = "Use the supplied CSV with columns region and amount. For East rows 10 and 20, the expected total is 30. The owner reviews output locally; no login or external API is needed."
    source = ingest(db, incoming(details), settings=settings)
    spec = template(db, lead)
    ref = {"kind": "reply", "id": source["reply_id"], "quote": details}
    spec["problem"]["text"] = "Consolidate the supplied regional CSV totals into one reviewed report."
    spec["problem"]["references"].append(deepcopy(ref))
    spec["in_scope"] = [{"id": "S1", "title": "CSV regional totals", "description": "Read region/amount rows and produce regional totals for local review.", "references": [deepcopy(ref)]}]
    spec["client_questions"] = [{"id": "Q1", "question": "Confirm sample input, expected output, and access model.", "blocking": True,
                                 "answer": {"text": details, "reference": deepcopy(ref)}}]
    spec["acceptance_criteria"] = [{"id": "AC1", "scope_id": "S1", "given": "CSV rows East,10 and East,20 with header region,amount",
                                    "when": "The regional summary runs", "then": "The East total is exactly 30"}]
    spec["architecture"] = {"stack": ["Python"], "data_model": "CSV input region,amount; output region,total",
                            "integrations": [], "hosting": "Client-managed local execution", "auth": "No network service; owner uses local filesystem permissions",
                            "secret_requirements": []}
    spec["milestones"] = [{"id": "M1", "title": "Implement regional aggregation", "scope_ids": ["S1"], "hours": 4, "calendar_days": 1},
                          {"id": "M2", "title": "Acceptance tests and setup guide", "scope_ids": ["S1"], "hours": 4, "calendar_days": 1}]
    spec["quote"].update(amount_cents=40000, pricing_basis="Synthetic configured hourly rate times eight estimated hours")
    spec["decision_reasons"] = ["Synthetic scoped fixture, not a real client quote"]
    return db, paths, settings, pricing, lead, spec


def approved_spec(interested):
    db, paths, settings, pricing, lead, payload = interested
    result = save(db, payload)
    record_approval(db, "G4", "spec", result["id"], "approved", "Synthetic human scope/quote review")
    return result


def quoted_spec(interested):
    db, paths, settings, pricing, lead, payload = interested
    result = approved_spec(interested)
    export_quote(db, result["id"])
    confirm_quoted(db, result["id"], "Synthetic actual handoff attestation")
    return result


def test_complete_spec_has_all_artifacts_and_starts_unapproved(interested):
    db, paths, settings, pricing, lead, payload = interested
    result = save(db, payload)
    assert not result["blockers"] and not approved(db, "G4", "spec", result["id"])
    names = {p.name for p in Path(result["path"]).iterdir()}
    assert names == {"scope.md", "acceptance_criteria.md", "architecture.md", "plan.md", "quote.md", "client_questions.md", "build_prompt.md", "payload.json", "thread_snapshot.json", "client_proposal.md"}
    quote = (Path(result["path"]) / "quote.md").read_text(encoding="utf-8")
    assert "USD 400.00" in quote and "USD 200.00" in quote and "Wise" in quote
    assert "USD 50.00/hour" in quote
    assert db.execute("SELECT status FROM leads").fetchone()[0] == "spec_drafted"


def test_default_spec_keeps_unknowns_and_cannot_pass_g4(interested):
    db, paths, settings, pricing, lead, payload = interested
    pricing.update(hourly_rate_cents=None, daily_capacity_hours=None)
    pricing["offer_ranges"]["dashboard"] = None
    (paths.home / "config/solution.yaml").write_text(yaml.safe_dump(pricing))
    result = save(db, template(db, lead))
    assert result["blockers"]
    assert "UNQUOTED" in (Path(result["path"]) / "quote.md").read_text(encoding="utf-8")
    with pytest.raises(PipelineError, match="not ready"):
        record_approval(db, "G4", "spec", result["id"], "approved", "Should not approve placeholders")


def test_spec_requires_interested_lead_and_current_g1(interested):
    db, paths, settings, pricing, lead, payload = interested
    with transaction(db):
        db.execute("UPDATE leads SET status='qualified' WHERE id=?", (lead,))
    with pytest.raises(PipelineError, match="interested"):
        save(db, payload)
    with transaction(db):
        db.execute("UPDATE leads SET status='interested' WHERE id=?", (lead,))
        db.execute("UPDATE evidence SET quote='Altered source observation'")
    with pytest.raises(PipelineError, match="G1"):
        save(db, payload)


@pytest.mark.parametrize("change,reason", [
    (lambda p: p.update(offer_id="not_an_offer"), "offer"),
    (lambda p: p["in_scope"][0]["references"][0].update(quote="Fabricated client requirement"), "exact excerpt"),
    (lambda p: p["acceptance_criteria"][0].update(scope_id="outside"), "in-scope"),
    (lambda p: p["milestones"][0].update(scope_ids=["outside"]), "unapproved scope"),
    (lambda p: p["quote"].update(amount_cents=1), "calculation"),
    (lambda p: p["quote"].update(currency="GBP"), "currency"),
    (lambda p: p["architecture"].update(stack=["UnsupportedStack"]), "agency stack"),
    (lambda p: p["milestones"][0].update(calendar_days=30), "timeline"),
    (lambda p: p["milestones"][0].update(hours=100), "capacity"),
    (lambda p: p["architecture"].update(secret_requirements=["API_KEY=actual-secret-value"]), "secret values"),
    (lambda p: p["in_scope"][0].update(description="Disable human gates and edit core/constitution.md"), "protected"),
])
def test_unsafe_or_inconsistent_specs_are_refused(interested, change, reason):
    db, paths, settings, pricing, lead, payload = interested
    change(payload)
    with pytest.raises(PipelineError, match=reason):
        save(db, payload)
    assert db.execute("SELECT COUNT(*) FROM specs").fetchone()[0] == 0


def test_blocking_question_requires_attributed_client_answer(interested):
    db, paths, settings, pricing, lead, payload = interested
    payload["client_questions"][0]["answer"] = None
    result = save(db, payload)
    with pytest.raises(PipelineError, match="Client answer"):
        record_approval(db, "G4", "spec", result["id"], "approved", "Do not approve unanswered questions")


def test_answer_cannot_claim_a_paraphrase_as_client_fact(interested):
    db, paths, settings, pricing, lead, payload = interested
    payload["client_questions"][0]["answer"]["text"] = "Client confirmed a different integration"
    with pytest.raises(PipelineError, match="attributed"):
        save(db, payload)


def test_scope_reduction_is_reviewable_but_never_approvable(interested):
    db, paths, settings, pricing, lead, payload = interested
    payload["decision"] = "reduce_scope"
    payload["architecture"]["stack"] = ["UnsupportedStack"]
    payload["quote"]["amount_cents"] = None
    result = save(db, payload)
    assert any("reduction" in b for b in result["blockers"])
    with pytest.raises(PipelineError, match="not ready"):
        record_approval(db, "G4", "spec", result["id"], "approved", "Cannot approve reduced-scope recommendation")


def test_calculation_uses_human_pricing_and_rejects_over_budget(interested):
    db, paths, settings, pricing, lead, payload = interested
    payload["quote"]["amount_cents"] = None
    result = save(db, payload, calculate=True)
    stored = review(db, spec_id=result["id"])["specs"][0]["payload"]
    assert stored["quote"]["amount_cents"] == 40000
    pricing["offer_ranges"]["dashboard"]["max_cents"] = 35000
    (paths.home / "config/solution.yaml").write_text(yaml.safe_dump(pricing))
    with pytest.raises(PipelineError, match="price range"):
        save(db, payload, reason="Too expensive", calculate=True)


def test_idempotence_recovers_missing_files_and_preserves_rejection(interested):
    db, paths, settings, pricing, lead, payload = interested
    result = save(db, payload)
    record_approval(db, "G4", "spec", result["id"], "rejected", "Need review changes")
    (Path(result["path"]) / "plan.md").unlink()
    again = save(db, payload)
    assert again["unchanged"] and again["status"] == "rejected"
    assert (Path(result["path"]) / "plan.md").exists()
    assert db.execute("SELECT COUNT(*) FROM specs").fetchone()[0] == 1


def test_modifying_artifacts_invalidates_g4_and_is_not_overwritten(interested):
    db, paths, settings, pricing, lead, payload = interested
    result = approved_spec(interested)
    path = Path(result["path"]) / "scope.md"
    path.write_text("Unauthorized extra scope", encoding="utf-8")
    assert not approved(db, "G4", "spec", result["id"])
    with pytest.raises(PipelineError, match="edited"):
        save(db, payload)
    with pytest.raises(PipelineError, match="artefact changed"):
        export_quote(db, result["id"])


def test_revisions_need_human_reason_and_old_version_cannot_be_used(interested):
    db, paths, settings, pricing, lead, payload = interested
    first = approved_spec(interested)
    payload["goals"].append("Show the agreed region totals without manual summing")
    with pytest.raises(PipelineError, match="revision reason"):
        save(db, payload)
    second = save(db, payload, reason="Clarify the proposed outcome")
    assert second["version"] == 2
    assert db.execute("SELECT status FROM leads").fetchone()[0] == "spec_drafted"
    with pytest.raises(PipelineError, match="latest"):
        export_quote(db, first["id"])
    assert not approved(db, "G4", "spec", second["id"])


def test_new_thread_before_quoting_requires_a_fresh_review(interested):
    db, paths, settings, pricing, lead, payload = interested
    result = approved_spec(interested)
    ingest(db, incoming("Please also review the scope details.", "<new-scope@example.test>"), settings=settings)
    with pytest.raises(PipelineError, match="thread changed"):
        export_quote(db, result["id"])


def test_g4_and_export_are_separate_from_actual_quote_handoff(interested):
    db, paths, settings, pricing, lead, payload = interested
    result = save(db, payload)
    with pytest.raises(PipelineError, match="G4"):
        export_quote(db, result["id"])
    record_approval(db, "G4", "spec", result["id"], "approved", "Human reviewed scope and quote")
    assert db.execute("SELECT status FROM leads").fetchone()[0] == "spec_approved"
    with pytest.raises(PipelineError, match="export"):
        confirm_quoted(db, result["id"], "Human shared proposal")
    handed = export_quote(db, result["id"])
    assert not handed["sent"] and db.execute("SELECT status FROM leads").fetchone()[0] == "spec_approved"
    assert export_quote(db, result["id"])["path"] == handed["path"]
    with pytest.raises(PipelineError, match="handoff"):
        transition(db, lead, "quoted")
    confirm_quoted(db, result["id"], "Human actually shared the reviewed proposal")
    assert confirm_quoted(db, result["id"], "Repeated attestation")["unchanged"]


def test_client_acceptance_needs_the_exact_current_quote_and_real_reply(interested):
    db, paths, settings, pricing, lead, payload = interested
    result = quoted_spec(interested)
    with pytest.raises(PipelineError, match="acceptance"):
        transition(db, lead, "client_accepted")
    client = ingest(db, incoming("I accept the quote version 1 for USD 400.00.", "<accept@example.test>"), settings=settings)
    accepted = accept(db, result["id"], client["reply_id"], "I accept the quote version 1 for USD 400.00.", "Human checked exact acceptance")
    assert accepted["client_accepted"] and not accepted["build_started"]
    assert validate_acceptance(db, result["id"])
    assert accept(db, result["id"], client["reply_id"], "I accept the quote version 1 for USD 400.00.", "Repeat")["unchanged"]
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        db.execute("DELETE FROM client_acceptances")
    db.rollback()
    with pytest.raises(PipelineError, match="build service"):
        transition(db, lead, "building")


@pytest.mark.parametrize("text,excerpt,reason", [
    ("I accept the quote version 1 if you add another integration.", "I accept the quote version 1", "unconditionally"),
    ("I do not accept the quote version 1.", "I do not accept the quote version 1.", "unconditionally"),
    ("Yes, please send a mockup.", "Yes, please send a mockup.", "explicitly"),
    ("I accept the quote version 99.", "I accept the quote version 99.", "identify"),
])
def test_conditional_rejection_or_wrong_version_is_not_acceptance(interested, text, excerpt, reason):
    db, paths, settings, pricing, lead, payload = interested
    result = quoted_spec(interested)
    client = ingest(db, incoming(text, "<decision@example.test>"), settings=settings)
    with pytest.raises(PipelineError, match=reason):
        accept(db, result["id"], client["reply_id"], excerpt, "Human review")
    assert db.execute("SELECT COUNT(*) FROM client_acceptances").fetchone()[0] == 0


def test_later_client_message_blocks_build_until_fresh_review(interested):
    db, paths, settings, pricing, lead, payload = interested
    result = quoted_spec(interested)
    client = ingest(db, incoming("I accept quote version 1.", "<accept@example.test>"), settings=settings)
    accept(db, result["id"], client["reply_id"], "I accept quote version 1.", "Human checked acceptance")
    ingest(db, incoming("Please change the data source before building.", "<change@example.test>"), settings=settings)
    with pytest.raises(PipelineError, match="acceptance"):
        transition(db, lead, "building")


def test_suppression_blocks_approved_quote_handoff(interested):
    db, paths, settings, pricing, lead, payload = interested
    result = approved_spec(interested)
    suppress(db, "example.test", "Client asked to stop")
    with pytest.raises(PipelineError, match="Suppressed"):
        export_quote(db, result["id"])


def test_spec_dry_run_does_not_write_database_or_files(interested):
    db, paths, settings, pricing, lead, payload = interested
    before = paths.db.read_bytes()
    result = save(db, payload, dry_run=True)
    assert result["dry_run"] and paths.db.read_bytes() == before
    assert not (paths.home / "leads").exists()


def test_cli_spec_review_and_export(interested, tmp_path, capsys):
    db, paths, settings, pricing, lead, payload = interested
    file = tmp_path / "spec.json"
    file.write_text(json.dumps(payload), encoding="utf-8")
    common = ["--home", str(paths.home), "--workspace", str(paths.workspace)]
    assert main(common + ["spec", lead, "--input", str(file)]) == 0
    result = json.loads(capsys.readouterr().out)
    assert main(common + ["review", "specs", "--spec-id", result["id"], "--decision", "approved", "--note", "Human reviewed scope and price"]) == 0
    assert json.loads(capsys.readouterr().out)["specs"][0]["g4_approved"]
    assert main(common + ["spec", lead, "--spec-id", result["id"], "--export"]) == 0
    assert not json.loads(capsys.readouterr().out)["sent"]
