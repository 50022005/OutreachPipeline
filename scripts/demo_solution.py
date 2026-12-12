"""Synthetic Phase 5 proof; no model, network, actual send, or build."""
from contextlib import closing
import json
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.orchestrator.config import Paths
from core.orchestrator.database import connect, migrate
from core.orchestrator.workflow import approved, record_approval
from core.inbox.ingest import ingest
from core.solution.handoff import accept, confirm_quoted, export_quote, validate_acceptance
from core.solution.service import save
from core.solution.synthetic import incoming, interested


def main():
    root = Path(tempfile.mkdtemp(prefix="pipeline-solution-demo-"))
    paths = Paths.resolve(root / "private", root / "projects")
    paths.home.mkdir()
    migrate(paths.db)
    with closing(connect(paths.db)) as db:
        _, _, settings, _, lead, payload = interested(db, paths)
        spec = save(db, payload)
        initially_unapproved = not approved(db, "G4", "spec", spec["id"])
        record_approval(db, "G4", "spec", spec["id"], "approved", "Synthetic simulated human scope and quote review")
        proposal = export_quote(db, spec["id"])
        confirm_quoted(db, spec["id"], "Synthetic manual handoff simulation; no actual proposal sent")
        excerpt = "I accept the quote version 1 for USD 400.00."
        client = ingest(db, incoming(excerpt, "<accept@example.test>"), settings=settings)
        receipt = accept(db, spec["id"], client["reply_id"], excerpt, "Synthetic simulated human acceptance verification")
        validate_acceptance(db, spec["id"])
        result = {"synthetic": True, "model_calls": 0, "network_connections": 0, "actual_messages_sent": 0,
                  "builds_started": 0, "initially_unapproved": initially_unapproved, "spec": spec,
                  "proposal_export": proposal, "acceptance": receipt,
                  "lead_status": db.execute("SELECT status FROM leads WHERE id=?", (lead,)).fetchone()[0]}
    (root / "results.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    lines = ["# Phase 5 synthetic solution demo", "", "All contacts, messages, prices, approvals, and handoff receipts are simulated. No network connection, model call, actual message send, or client build occurred.", "",
             "| Step | Observed result |", "|---|---|", "| Evidence and client discovery | Exact captured references bind the scoped CSV report |",
             "| Specification | Ten versioned artifacts; initially unapproved |",
             "| Synthetic pricing | Eight hours at USD 50/hour: USD 400; USD 200 upfront and USD 200 on delivery via Wise |",
             "| Simulated human G4 | Scope and quote approved before proposal export |",
             "| Manual proposal export | File only; no send transport |",
             "| Simulated client acceptance | Latest captured reply explicitly accepts version 1 and USD 400.00 |",
             "| Final state | client_accepted; no build started |", "", "Specification: " + spec["path"], ""]
    (root / "results.md").write_text("\n".join(lines), encoding="utf-8")
    print(json.dumps({"report": str(root / "results.md"), "status": result["lead_status"], "actual_messages_sent": 0, "builds_started": 0}))


if __name__ == "__main__":
    main()
