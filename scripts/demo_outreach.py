"""Run the Phase 3 workflow on explicitly synthetic data in a fresh temp home."""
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
from core.outreach.delivery import export, schedule
from core.outreach.drafts import save_draft, template
from core.research.leads import qualify, scout


def main():
    folder = Path(tempfile.mkdtemp(prefix="pipeline-outreach-demo-"))
    paths = Paths.resolve(folder / "private", folder / "projects")
    initialize(paths)
    fixture = json.loads((ROOT / "agents/qualifier/evals/cases.json").read_text(encoding="utf-8"))["base"]
    sender = json.loads((ROOT / "agents/outreach_writer/evals/cases.json").read_text(encoding="utf-8"))["sender"]
    settings = {**load_yaml(ROOT / "config/stella.yaml"), **sender}
    (paths.home / "config/stella.yaml").write_text(yaml.safe_dump(settings), encoding="utf-8")
    with connect(paths.db) as db:
        ident = scout(db, fixture["bundle"], settings)["results"][0]["id"]
        qualify(db, {ident: fixture["assessment"]}, settings, load_yaml(ROOT / "workflows/stella-outreach/offers.yaml"), home=paths.home)
        record_approval(db, "G1", "lead", ident, "approved", "Synthetic demo: simulated human evidence review")
        drafts = []
        for number in range(4):
            payload = template(db, ident, kind="initial" if number == 0 else "followup", sequence=number)
            result = save_draft(db, payload, settings, home=paths.home)
            record_approval(db, "G2", "email", result["id"], "approved", "Synthetic demo: simulated human copy review")
            drafts.append(result)
        exported = export(db, settings, paths.home)
        confirm_manual_send(db, drafts[0]["id"], note="Synthetic simulation only: no email was actually sent")
        timing = schedule(db, settings, lead_id=ident)
        result = {"synthetic": True, "network_requests": 0, "model_calls": 0, "emails_actually_sent": 0,
                  "private_home": str(paths.home), "drafts": drafts, "export": exported, "followups": timing["followups"]}
    (folder / "results.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    lines = ["# Phase 3 synthetic outreach demo", "", "All company, source, sender, address, approval, and send records in this demo are synthetic fixtures.",
             "No network requests, model calls, or real messages were sent.", "", "## Results", "", "- Four validated drafts; each received a simulated human G2 decision.",
             "- One initial email exported to a private CSV; follow-ups were withheld until due.", "- A simulated manual-send confirmation enabled the first follow-up schedule.",
             "- The next follow-up is four days after the simulated actual send time; later follow-ups remain unscheduled.", "", "## Initial message", "",
             "Subject: " + drafts[0]["subject"], "", drafts[0]["body"], "", "## Files", "", "Private CSV: " + exported["path"], "Private home: " + str(paths.home)]
    (folder / "results.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps({"report": str(folder / "results.md"), "drafts": len(drafts), "exported": exported["emails"], "actually_sent": 0}))


if __name__ == "__main__":
    main()
