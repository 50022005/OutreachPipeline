"""Create real neutral proposal branches using a disposable synthetic engine."""
from contextlib import closing
import json
from pathlib import Path
import shutil
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.builds.repository import git
from core.evolution.proposals import forge, propose
from core.evolution.synthetic import forge_payload, improvement
from core.orchestrator.config import ROOT, Paths
from core.orchestrator.database import connect, migrate


def main():
    destination = Path(tempfile.mkdtemp(prefix="pipeline-evolution-demo-"))
    root = destination / "neutral-engine-fixture"
    root.mkdir()
    for name in ("agents", "config", "workflows", "knowledge", ".claude"):
        shutil.copytree(ROOT / name, root / name)
    for name in ("registry.yaml", "AGENTS.md", "CLAUDE.md", "GEMINI.md", "stella-pipeline-master-prompt.md", "stella-pipeline-master-prompt-v2.md", "core/constitution.md", "core/guards/approved-agents.json"):
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, target)
    git(root, "init", "--quiet", "--initial-branch=codex/demo")
    git(root, "add", "-A")
    git(root, "commit", "--quiet", "-m", "Disposable neutral fixture baseline; no live engine changes")
    initial = git(root, "rev-parse", "HEAD")
    paths = Paths.resolve(destination / "private", destination / "projects")
    paths.home.mkdir()
    migrate(paths.db)
    with closing(connect(paths.db)) as db:
        improvement_result = propose(db, improvement(root), root=root)
        forge_result = forge(db, forge_payload(), root=root)
        assert git(root, "rev-parse", "HEAD") == initial
        assert not db.execute("SELECT 1 FROM evolution_reviews").fetchone()
        assert not db.execute("SELECT 1 FROM evolution_applications").fetchone()
        result = {"synthetic": True, "model_calls": 0, "active_engine_changed": False,
                  "improvement": improvement_result, "forge": forge_result, "human_review_pending": True}
    (destination / "results.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    lines = ["# Phase 7 synthetic evolution proof", "", "The source engine was not committed, merged, or modified by this demo. A disposable neutral fixture supplied the committed baseline. Branches, diffs, and deterministic evaluation results below are real; no human review/application or model invocation was fabricated.", "",
             "| Proposal | Baseline / candidate cases | State |", "|---|---|---|",
             f"| Prompt improvement | {improvement_result['checks']['baseline_passed']} / {improvement_result['checks']['candidate_passed']} | Human review pending |",
             f"| Proposed format checker | {forge_result['checks']['baseline_passed']} / {forge_result['checks']['candidate_passed']} | Proposed, no tools or budget; human registration review pending |", "",
             "Improvement diff: " + improvement_result["patch"], "Forge diff: " + forge_result["patch"], "",
             "The new agent adds five strict schema cases. This does not measure model quality or business usefulness. No protected permission record was changed. Human version/registration review and separate permission-record synchronization remain mandatory before application receipts.", ""]
    (destination / "results.md").write_text("\n".join(lines), encoding="utf-8")
    print(json.dumps({"report": str(destination / "results.md"), "prompt_cases": improvement_result["checks"]["candidate_passed"], "forge_cases": forge_result["checks"]["candidate_passed"], "human_review_pending": True}))


if __name__ == "__main__":
    main()
