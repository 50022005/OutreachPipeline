import json
from pathlib import Path
import shutil
import subprocess

import pytest

from adapters.render import render
from core.guards.checks import check, check_permissions
from core.orchestrator.cli import doctor, initialize, main
from core.orchestrator.config import ROOT, Paths, PipelineError, load_yaml
from core.orchestrator.database import connect
from core.orchestrator.security import redact


def test_init_is_idempotent_and_doctor_is_offline(paths):
    first = initialize(paths)
    assert first["doctor"]["database"] == "ok"
    env = paths.home / ".env"
    env.write_text("# Private human customization\n", encoding="utf-8")
    before = paths.db.read_bytes()
    initialize(paths)
    assert env.read_text() == "# Private human customization\n"
    with connect(paths.db) as db:
        assert db.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0] == 8
    assert doctor(paths)["outbound"] == "disabled"


def test_dry_init_has_no_filesystem_side_effects(paths):
    assert initialize(paths, dry_run=True)["dry_run"]
    assert not paths.home.exists()
    assert not paths.workspace.exists()


@pytest.mark.parametrize("home,workspace", [(ROOT / "private", None), (ROOT.parent, None), (None, ROOT / "projects")])
def test_private_paths_cannot_overlap_engine(home, workspace):
    with pytest.raises(PipelineError, match="separate"):
        Paths.resolve(home, workspace)


def test_private_paths_cannot_overlap_each_other(tmp_path):
    with pytest.raises(PipelineError, match="overlap"):
        Paths.resolve(tmp_path / "private", tmp_path / "private/projects")


def test_cli_reports_actionable_errors_and_has_no_implicit_init(paths, capsys):
    assert main(["--home", str(paths.home), "--workspace", str(paths.workspace), "doctor"]) == 2
    assert "run pipeline init" in capsys.readouterr().err
    assert not paths.home.exists()


def test_smoke_requires_explicit_external_opt_in(paths, capsys):
    initialize(paths)
    assert main(["--home", str(paths.home), "--workspace", str(paths.workspace), "doctor", "--smoke"]) == 2
    assert "--allow-external" in capsys.readouterr().err
    assert not list((paths.home / "runs").iterdir())


def test_guard_rejects_permission_or_status_increase():
    registry = load_yaml(ROOT / "registry.yaml")
    baseline = json.loads((ROOT / "core/guards/approved-agents.json").read_text())
    registry["agents"][0]["tools"] = ["send_email"]
    with pytest.raises(PipelineError, match="approved permission"):
        check_permissions(registry, baseline)


def test_generated_file_drift_is_detected(tmp_path):
    shutil.copytree(ROOT / "agents", tmp_path / "agents")
    shutil.copyfile(ROOT / "registry.yaml", tmp_path / "registry.yaml")
    render(tmp_path)
    (tmp_path / "AGENTS.md").write_text("Drift", encoding="utf-8")
    with pytest.raises(PipelineError, match="out of sync"):
        render(tmp_path, check=True)


def test_staged_constitution_edit_is_blocked_and_index_is_checked(tmp_path):
    # Build an isolated repository, never stage or modify the user's engine checkout.
    for folder in ("agents", "core/guards"):
        shutil.copytree(ROOT / folder, tmp_path / folder)
    shutil.copyfile(ROOT / "registry.yaml", tmp_path / "registry.yaml")
    (tmp_path / "core/constitution.md").write_text("Original constitution", encoding="utf-8")
    render(tmp_path)
    def git(*args):
        return subprocess.run(["git", "-C", str(tmp_path), *args], check=True, capture_output=True)
    git("init")
    git("add", ".")
    git("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-m", "Initial")
    (tmp_path / "core/constitution.md").write_text("Weakened constitution", encoding="utf-8")
    git("add", "core/constitution.md")
    with pytest.raises(PipelineError, match="Human-reviewed"):
        check(tmp_path, staged=True)
    check(tmp_path, staged=True, human_approved=True)
    # A correct working-tree file must not hide a broken file already in the index.
    (tmp_path / "AGENTS.md").write_text("Broken generated instructions", encoding="utf-8")
    git("add", "AGENTS.md")
    render(tmp_path)
    with pytest.raises(PipelineError, match="out of sync"):
        check(tmp_path, staged=True, human_approved=True)


def test_log_redaction():
    result = redact("api_key=secret-value Authorization: Bearer xyz known-secret", ["known-secret"])
    assert "secret-value" not in result and "xyz" not in result and "known-secret" not in result
