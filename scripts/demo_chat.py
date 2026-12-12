"""A real manual-input chat handoff with synthetic evidence, stopping at G1."""
from contextlib import closing
import json
from pathlib import Path
import sys
import tempfile

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.orchestrator.assist import apply, prepare, status
from core.orchestrator.config import ROOT, Paths
from core.orchestrator.database import connect, migrate
from core.reporting.metrics import snapshot
from core.reporting.supervisor import health, save


def main():
    root = Path(tempfile.mkdtemp(prefix="pipeline-chat-demo-"))
    paths = Paths.resolve(root / "private", root / "projects")
    paths.home.mkdir()
    (paths.home / "config").mkdir()
    settings = yaml.safe_load((ROOT / "config/stella.yaml").read_text())
    settings["niche"] = "Synthetic business research only"
    (paths.home / "config/stella.yaml").write_text(yaml.safe_dump(settings))
    migrate(paths.db)
    base = json.loads((ROOT / "agents/qualifier/evals/cases.json").read_text())["base"]
    with closing(connect(paths.db)) as db:
        scout_task = prepare(db, "scout", operator_snapshots=True)
        intake = apply(db, paths, scout_task["packet_id"], base["bundle"])
        lead = intake["result"]["results"][0]["id"]
        qualification = prepare(db, "qualify", lead_id=lead)
        apply(db, paths, qualification["packet_id"], base["assessment"])
        next_action = status(db, settings)
        metrics = snapshot(db)
        brief = save(db, "weekly", metrics, health(db, metrics))
        assert not db.execute("SELECT 1 FROM approvals").fetchone()
        assert not db.execute("SELECT 1 FROM agent_runs").fetchone()
        result = {"synthetic_evidence": True, "actual_messages_sent": 0, "background_model_calls": 0,
                  "hosted_chat_usage": "unmeasured; not reported as free", "next": next_action, "brief": brief,
                  "human_G1_pending": True, "private_home": str(paths.home)}
    (root / "results.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    lines = ["# Chat-first pipeline proof", "", "Synthetic public-source fixtures were submitted through the same typed path used by a current Codex chat. The saved packets, intake, qualification, and report are real. No background runner, API key, mailbox credential, human approval, actual client research, or message send was used or fabricated.", "",
             "| Step | Result |", "|---|---|", "| Research packet | Target niche only; sender details not required yet |",
             "| Typed intake and qualification | Existing evidence/dedupe/suppression validators applied |", "| Resume | Human G1 lead review pending |",
             "| Background runs | None |", "| Hosted-chat usage | Unknown locally; not labeled zero/free |", "",
             "Private brief: " + brief["path"], "Private home: " + str(paths.home), ""]
    (root / "results.md").write_text("\n".join(lines), encoding="utf-8")
    print(json.dumps({"report": str(root / "results.md"), "brief": brief["path"], "next_action": "human_G1", "background_model_calls": 0}))


if __name__ == "__main__":
    main()
