"""Synthetic accepted-spec build and clean-checkout QA; no client or model calls."""
from contextlib import closing
import json
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.orchestrator.config import Paths
from core.orchestrator.database import connect, migrate
from core.builds.qa import run
from core.builds.service import build
from core.builds.synthetic import accepted, manifest, plan


def main():
    root = Path(tempfile.mkdtemp(prefix="pipeline-build-demo-"))
    paths = Paths.resolve(root / "private", root / "projects")
    paths.home.mkdir()
    migrate(paths.db)
    with closing(connect(paths.db)) as db:
        lead, spec_id, _ = accepted(db, paths)
        committed = build(db, paths, lead, manifest(lead, spec_id))
        report = run(db, committed["build_id"], plan(), allow_execution=True,
                     note="Phase 6 explicitly authorized dummy-project proof; execute these synthetic local checks only")
        if not report["passed"]:
            print(json.dumps({"passed": False, "qa_report": report["path"]}))
            return 1
        # No human trial or G5 is fabricated: the demonstration stops for real review.
        result = {"synthetic": True, "model_calls": 0, "actual_messages_sent": 0, "client_builds": 0,
                  "dummy_build": committed, "qa": report, "g5_approved": False, "delivered": False,
                  "lead_status": db.execute("SELECT status FROM leads WHERE id=?", (lead,)).fetchone()[0]}
        (root / "results.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
        lines = ["# Phase 6 dummy build proof", "", "All leads, correspondence, prices, G1–G4 decisions, and client acceptance records are simulated. The local dummy project and its command results are real. No model, client contact, deployment, payment, or client build occurred.", "",
                 "| Step | Observed result |", "|---|---|", "| Accepted specification | Bound to synthetic captured client acceptance and G4 |",
                 "| Build | Separate Git repository; two milestone commits; README, tests, placeholder environment example |",
                 "| Independent QA | Fresh clone; nine command categories; exact per-criterion CLI output |",
                 "| Edge/security | Empty, malformed, decimal, large, negative, and wrong-type inputs; formula-like region rejection |",
                 "| Audit limits | Standard library dependency inventory; Python runtime type-contract tests; no static typechecker or runtime advisory score claimed |",
                 "| G5 | Pending an actual human product trial and review; no delivery export or handoff |", "",
                 "Build repository: " + committed["repo_path"], "QA report: " + report["path"], "Clean QA checkout: " + report["checkout"], "",
                 "Review commands (after trying the product yourself):", "", "```text",
                 f'pipeline --home "{paths.home}" --workspace "{paths.workspace}" review builds --build-id {committed["build_id"]} --tried --decision approved --note "Describe actual product trial and review"', "```", ""]
        (root / "results.md").write_text("\n".join(lines), encoding="utf-8")
        print(json.dumps({"report": str(root / "results.md"), "qa_report": report["path"], "status": result["lead_status"], "g5_approved": False}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
