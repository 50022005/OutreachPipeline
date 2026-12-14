from core.builds.delivery import trial
from core.reporting.review import review
from core.solution.service import save
from test_outreach import outreach as outreach
from test_solution import interested as interested
from test_builds import project as project, passed


def test_supervisor_lead_card_retains_existing_human_approval_without_writing(outreach):
    db, _, _, lead = outreach
    before = db.total_changes
    card = review(db, "G1", lead)
    assert card["automated_checks_passed"] and card["existing_human_approval"]
    assert card["material"]["evidence"] and card["material"]["sources"]
    assert not card["can_approve"] and db.total_changes == before


def test_supervisor_spec_card_checks_scope_and_quote_but_does_not_approve(interested):
    db, _, _, _, _, payload = interested
    spec = save(db, payload)
    before = db.total_changes
    card = review(db, "G4", spec["id"])
    assert card["automated_checks_passed"] and not card["existing_human_approval"]
    assert card["material"]["specs"][0]["payload"]["quote"]["amount_cents"] == 40000
    assert db.total_changes == before


def test_supervisor_cannot_replace_human_product_trial_or_g5(project):
    db = project[0]
    ident = passed(project)
    card = review(db, "G5", ident)
    assert not card["automated_checks_passed"] and not card["existing_human_approval"]
    trial(db, ident, "Synthetic operator product trial; no actual client delivery")
    before = db.total_changes
    card = review(db, "G5", ident)
    assert card["automated_checks_passed"] and not card["existing_human_approval"]
    assert db.total_changes == before
