"""Supervisor preflight cards: read-only checks and human decision preparation."""
from core.orchestrator.config import PipelineError
from core.orchestrator.workflow import approved, entity, is_suppressed


HUMAN_CHECKS = {
    "G1": ["Check the observation in context and whether this business fits your offer."],
    "G2": ["Check tone, factual meaning, offer fit, and whether you want this exact email sent to this recipient."],
    "G3": ["Check the answer addresses the actual reply and makes only commitments you authorize."],
    "G4": ["Accept responsibility for scope, estimates, price, and client-facing commitments."],
    "G5": ["Try the product yourself and decide whether it is ready for this client."],
}


def review(db, gate, ident):
    if gate not in HUMAN_CHECKS:
        raise PipelineError("Choose supervisor gate G1–G5")
    kind = {"G1": "lead", "G2": "email", "G3": "email", "G4": "spec", "G5": "build"}[gate]
    row = entity(db, kind, ident)
    errors = []
    material = dict(row)
    try:
        if gate == "G1":
            from core.research.leads import review_leads
            material = review_leads(db, lead_id=ident)["leads"][0]
            if row["status"] != "qualified" or is_suppressed(db, row):
                raise PipelineError("Lead must be qualified and unsuppressed")
            if not material["evidence"] or not material["matches"] or not material["sources"] or not row["contact_email"]:
                raise PipelineError("Qualification needs captured evidence, offer match, sources, and business contact")
        elif gate in {"G2", "G3"}:
            from core.outreach.drafts import validate_stored
            if (gate == "G3") != (row["kind"] == "reply"):
                raise PipelineError("Replies need G3; outreach needs G2")
            compiled = validate_stored(db, ident)
            lead = entity(db, "lead", row["lead_id"])
            material.update(to=lead["contact_email"], claim_map=compiled["claim_map"])
            if is_suppressed(db, lead):
                raise PipelineError("Recipient is suppressed")
            if row["status"] == "sent":
                raise PipelineError("This message is already sent")
        elif gate == "G4":
            from core.solution.service import validate_current, review as specs
            material = specs(db, spec_id=ident)
            validate_current(db, ident, ready=True, current_thread=True)
        else:
            from core.builds.service import review as builds
            from core.builds.delivery import ready
            material = builds(db, ident)
            ready(db, ident)
    except PipelineError as exc:
        errors.append(str(exc))
    return {"gate": gate, "entity_id": ident, "automated_checks_passed": not errors,
            "errors": errors, "material": material, "human_checks": HUMAN_CHECKS[gate],
            "existing_human_approval": approved(db, gate, kind, ident),
            "recommendation": "blocked" if errors else "ready_for_human_review",
            "approval_recorded": False, "can_approve": False,
            "instructions": "The current chat acts as supervisor: inspect meaning and evidence, summarize issues, and request the user's decision for this exact material. Never invent approval or treat a standing request as approval of future emails."}
