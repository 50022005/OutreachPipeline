"""Synthetic offline demonstration data. All approvals, prices and handoffs are simulated."""
from copy import deepcopy
from email.message import EmailMessage
import json
import yaml
from core.orchestrator.config import ROOT
from core.orchestrator.workflow import confirm_manual_send, record_approval
from core.outreach.delivery import export
from core.outreach.drafts import save_draft, template as email_template
from core.inbox.ingest import ingest
from core.research.leads import qualify, scout
from core.solution.service import template

def incoming(text, ident="<scope@example.test>"):
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = "hello@example.test", "operator@synthetic.test", "Project discovery"
    msg["Message-ID"] = ident
    msg["In-Reply-To"] = "<initial@synthetic.test>"
    msg.set_content(text)
    return msg.as_bytes()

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
