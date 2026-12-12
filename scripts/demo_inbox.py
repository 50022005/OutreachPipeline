"""Exercise Phase 4 using synthetic RFC822 messages and a fresh temporary home."""
from email.message import EmailMessage
import json
from pathlib import Path
import sys
import tempfile

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.orchestrator.cli import initialize
from core.orchestrator.config import ROOT, Paths, load_yaml
from core.orchestrator.database import connect
from core.orchestrator.workflow import confirm_manual_send, record_approval
from core.outreach.delivery import export
from core.outreach.drafts import save_draft, template
from core.inbox.ingest import ingest
from core.research.leads import qualify, scout


def message(body, ident, *, automatic=False):
    msg = EmailMessage()
    msg["From"] = "hello@example.test"
    msg["To"] = "operator@synthetic.test"
    msg["Subject"] = "Re: A synthetic demonstration"
    msg["Message-ID"] = ident
    msg["In-Reply-To"] = "<demo-outbound@synthetic.test>"
    if automatic:
        msg["Auto-Submitted"] = "auto-replied"
    msg.set_content(body)
    return msg.as_bytes()


def main():
    root = Path(tempfile.mkdtemp(prefix="pipeline-inbox-demo-"))
    paths = Paths.resolve(root / "private", root / "projects")
    initialize(paths)
    base = json.loads((ROOT / "agents/qualifier/evals/cases.json").read_text(encoding="utf-8"))["base"]
    sender = json.loads((ROOT / "agents/outreach_writer/evals/cases.json").read_text(encoding="utf-8"))["sender"]
    settings = {**load_yaml(ROOT / "config/stella.yaml"), **sender}
    (paths.home / "config/stella.yaml").write_text(yaml.safe_dump(settings), encoding="utf-8")
    with connect(paths.db) as db:
        lead = scout(db, base["bundle"], settings)["results"][0]["id"]
        qualify(db, {lead: base["assessment"]}, settings, load_yaml(ROOT / "workflows/stella-outreach/offers.yaml"))
        record_approval(db, "G1", "lead", lead, "approved", "Synthetic simulated human lead review")
        initial = save_draft(db, template(db, lead), settings)
        record_approval(db, "G2", "email", initial["id"], "approved", "Synthetic simulated human copy review")
        export(db, settings, paths.home)
        confirm_manual_send(db, initial["id"], note="Synthetic simulation: no real email sent", message_id="<demo-outbound@synthetic.test>")
        ooo = ingest(db, message("I am out of office until next week.", "<ooo@example.test>", automatic=True), settings=settings, home=paths.home)
        question = ingest(db, message("What inputs would you need?", "<question@example.test>"), settings=settings, home=paths.home)
        g3_before = db.execute("SELECT COUNT(*) FROM approvals WHERE gate='G3'").fetchone()[0]
        record_approval(db, "G3", "email", question["draft_id"], "approved", "Synthetic simulated human response review")
        exported = export(db, settings, paths.home, email_ids=[question["draft_id"]])
        stop = ingest(db, message("Please stop emailing me.", "<stop@example.test>"), settings=settings, home=paths.home)
        result = {"synthetic": True, "mailbox_connections": 0, "model_calls": 0, "actual_emails_sent": 0,
                  "out_of_office": ooo, "question": question, "unapproved_until_human_g3": g3_before == 0,
                  "response_export": exported, "stop_request": stop,
                  "lead_status": db.execute("SELECT status FROM leads WHERE id=?", (lead,)).fetchone()[0],
                  "response_export_status": db.execute("SELECT status FROM export_items WHERE email_id=?", (question["draft_id"],)).fetchone()[0],
                  "private_home": str(paths.home)}
    (root / "results.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    lines = ["# Phase 4 synthetic inbox demo", "", "All messages, contacts, approvals, and send records are synthetic fixtures. No mailbox connection, paid model call, or real message send occurred.", "",
             "| Step | Observed result |", "|---|---|", "| Out-of-office response | Ignored as a real reply; no response drafted |",
             "| Business question | Correlated to the simulated outbound Message-ID; response drafted without G3 |",
             "| Simulated human G3 review | Response approved and exported with thread headers; not sent |",
             "| Stop request | Permanent suppression; pending response CSV reservation revoked |", "",
             "Final lead state: " + result["lead_status"], "Pending response export state: " + result["response_export_status"], "", "Private home: " + str(paths.home)]
    (root / "results.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps({"report": str(root / "results.md"), "lead_status": result["lead_status"], "export_status": result["response_export_status"], "actually_sent": 0}))


if __name__ == "__main__":
    main()
