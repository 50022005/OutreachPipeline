import json
from pathlib import Path

import pytest

from core.orchestrator.cli import main
from core.orchestrator.config import PipelineError
from core.orchestrator.database import transaction
from core.orchestrator.workflow import approved, record_approval, suppress, transition
from core.builds.contracts import CATEGORIES
from core.builds.delivery import confirm, export, trial
from core.builds.qa import run, validate_report
from core.builds.repository import git
from core.builds.runner import builder, reviewer
from core.builds.service import build, validate_build
from core.builds.synthetic import accepted, manifest, plan


@pytest.fixture
def project(db, paths):
    lead, spec_id, payload = accepted(db, paths)
    return db, paths, lead, manifest(lead, spec_id)


def quick_plan():
    """Synthetic passing commands for gate mechanics; no product-quality claim."""
    value = plan()
    for check in value["checks"]:
        check["argv"] = ["{python}", "-I", "-c", "print('Synthetic gate mechanics fixture')"]
    value["files"] = [{"path": "gate_fixture.py", "content": "print('Synthetic gate mechanics fixture; not a product test')\n"}]
    value["checks"][3]["argv"] = ["{python}", "-I", "{qa}/gate_fixture.py"]
    return value


def committed(project):
    db, paths, lead, payload = project
    result = build(db, paths, lead, payload)
    return result["build_id"]


def passed(project):
    db, _, _, _ = project
    ident = committed(project)
    report = run(db, ident, quick_plan(), allow_execution=True, note="Synthetic command execution permission")
    assert report["passed"]
    return ident


def test_accepted_build_commits_milestones_and_never_executes(project):
    db, paths, lead, payload = project
    preview = build(db, paths, lead)
    assert not preview["build_started"] and not paths.workspace.exists()
    result = build(db, paths, lead, payload)
    root = Path(result["repo_path"])
    assert root.parent == paths.workspace and not root.is_relative_to(paths.home)
    assert len(git(root, "log", "--oneline").splitlines()) == 2
    assert git(root, "branch", "--show-current") == "codex/build"
    assert (root / ".env.example").is_file() and not (root / ".env").exists()
    assert db.execute("SELECT status FROM leads").fetchone()[0] == "building"
    assert not db.execute("SELECT 1 FROM qa_reports").fetchone()
    assert build(db, paths, lead, payload)["unchanged"]
    assert db.execute("SELECT COUNT(*) FROM build_revisions").fetchone()[0] == 1


@pytest.mark.parametrize("path", ["../escape.py", "C:/escape.py", "folder\\escape.py", ".env", ".git/config", "secrets/key.txt", "key.pem", "NUL.py", "folder/../escape.py", "README.md."])
def test_builder_refuses_secret_control_or_escaping_paths(project, path):
    db, paths, lead, payload = project
    payload["files"][0]["path"] = path
    with pytest.raises(PipelineError):
        build(db, paths, lead, payload)
    assert not paths.workspace.exists()
    assert not db.execute("SELECT 1 FROM builds").fetchone()


@pytest.mark.parametrize("text", ["from pathlib import Path\nPath('.env').read_text()", "API_KEY=actual-secret-value", "-----BEGIN PRIVATE KEY-----"])
def test_builder_cannot_request_credentials_or_embed_secrets(project, text):
    db, paths, lead, payload = project
    payload["files"][0]["content"] = text
    with pytest.raises(PipelineError, match="secret|credential"):
        build(db, paths, lead, payload)


def test_unicode_build_is_rejected_before_creating_repository(project):
    db, paths, lead, payload = project
    payload["files"][0]["content"] = "🧪" * 26000
    with pytest.raises(PipelineError, match="UTF-8 byte allowance"):
        build(db, paths, lead, payload)
    assert not paths.workspace.exists()
    assert not db.execute("SELECT 1 FROM builds").fetchone()


def test_unicode_qa_file_is_rejected_before_execution(project):
    db, paths, _, _ = project
    ident = committed(project)
    value = quick_plan()
    value["files"][0]["content"] = "🧪" * 26000
    with pytest.raises(PipelineError, match="UTF-8 byte allowance"):
        run(db, ident, value, allow_execution=True, note="Synthetic QA test")
    assert not db.execute("SELECT 1 FROM qa_reports").fetchone()


@pytest.mark.parametrize("change,pattern", [
    (lambda p: p.update(spec_id="wrong"), "accepted spec"),
    (lambda p: p["milestones"][0].update(id="outside"), "milestone"),
    (lambda p: p["tests"][0].update(criterion_id="invented"), "criterion"),
    (lambda p: p["milestones"][0]["paths"].append("README.md"), "exactly one"),
    (lambda p: p["files"].append({"path": "APPROVED_SPEC.json", "content": "{}"}), "handoff"),
])
def test_builder_enforces_contract_coverage(project, change, pattern):
    db, paths, lead, payload = project
    change(payload)
    with pytest.raises(PipelineError, match=pattern):
        build(db, paths, lead, payload)


def test_changed_or_suppressed_acceptance_blocks_build(project):
    db, paths, lead, payload = project
    with transaction(db):
        db.execute("UPDATE replies SET raw_body='Changed client reply' WHERE id=(SELECT reply_id FROM client_acceptances)")
    with pytest.raises(PipelineError, match="acceptance"):
        build(db, paths, lead, payload)
    suppress(db, "example.test", "Synthetic stop")
    with pytest.raises(PipelineError, match="Suppressed"):
        build(db, paths, lead, payload)


def test_manual_import_cannot_claim_model_provenance(project):
    db, paths, lead, payload = project
    with pytest.raises(PipelineError, match="provenance"):
        build(db, paths, lead, payload, provenance={"runner": "codex", "model": "fake", "run_id": None})


def test_qa_requires_optin_and_dryrun_preserves_files_and_db(project):
    db, paths, lead, payload = project
    ident = committed(project)
    before = list(db.iterdump())
    assert run(db, ident, plan(), dry_run=True)["executed"] is False
    with pytest.raises(PipelineError, match="allow-execution"):
        run(db, ident, plan())
    assert list(db.iterdump()) == before
    assert not (paths.home / f"leads/{lead}/qa").exists()


@pytest.mark.parametrize("change,pattern", [
    (lambda p: p["checks"].pop(), "categories"),
    (lambda p: p["checks"][0].update(argv=["cmd", "/c", "echo ok"]), "shell"),
    (lambda p: p["checks"][0].update(argv=["{python}", ".env"]), "credentials"),
    (lambda p: p["checks"][3].update(criterion_ids=[]), "criterion"),
])
def test_qa_plan_cannot_omit_requirements_or_read_secrets(project, change, pattern):
    db, _, _, _ = project
    ident = committed(project)
    value = plan()
    change(value)
    with pytest.raises(PipelineError, match=pattern):
        run(db, ident, value, allow_execution=True, note="Synthetic")


def test_real_dummy_runs_all_independent_categories_and_exact_cli_output(project):
    db, _, _, _ = project
    ident = committed(project)
    result = run(db, ident, plan(), allow_execution=True, note="Execute synthetic dummy checks only")
    if not result["passed"]:
        pytest.fail(Path(result["path"]).read_text())
    assert Path(result["checkout"]) != Path(db.execute("SELECT repo_path FROM builds").fetchone()[0])
    record = validate_report(db, ident)
    checks = json.loads(record["results"])["checks"]
    assert len(checks) == len(CATEGORIES) and all(c["exit_code"] == 0 for c in checks)
    assert run(db, ident, plan())["unchanged"]
    assert not approved(db, "G5", "build", ident)
    with pytest.raises(PipelineError, match="product trial"):
        record_approval(db, "G5", "build", ident, "approved", "No trial yet")


def test_failed_qa_cannot_pass_by_replacing_plan_and_repairs_stop_at_three(project):
    db, paths, lead, payload = project
    ident = committed(project)
    broken = quick_plan()
    broken["checks"][0]["argv"] = ["{python}", "-I", "-c", "raise SystemExit(1)"]
    for number in range(1, 4):
        result = run(db, ident, broken, allow_execution=True, note="Synthetic failed QA")
        assert not result["passed"] and result["round"] == number
        with pytest.raises(PipelineError, match="Preserve"):
            run(db, ident, quick_plan(), allow_execution=True, note="Cannot relabel a failure")
        payload["summary"] += " repair"
        payload["files"][0]["content"] += "\n# Synthetic repair iteration\n"
        if number < 3:
            build(db, paths, lead, payload, reason="Synthetic repair after failed QA")
        else:
            assert result["escalated"]
            with pytest.raises(PipelineError, match="Three"):
                build(db, paths, lead, payload, reason="Forbidden fourth round")
    assert db.execute("SELECT COUNT(*) FROM qa_reports").fetchone()[0] == 3


def test_build_changes_invalidate_qa_and_g5(project):
    db, paths, _, _ = project
    ident = passed(project)
    trial(db, ident, "Synthetic manual product trial")
    record_approval(db, "G5", "build", ident, "approved", "Synthetic final human review")
    assert approved(db, "G5", "build", ident)
    root = Path(db.execute("SELECT repo_path FROM builds").fetchone()[0])
    (root / "report.py").write_text("print('changed')")
    assert not approved(db, "G5", "build", ident)
    with pytest.raises(PipelineError, match="changed"):
        export(db, ident)


def test_altered_qa_artifacts_block_delivery(project):
    db, paths, _, _ = project
    ident = passed(project)
    report = validate_report(db, ident)
    folder = (paths.home / report["report_path"]).parent
    (folder / "results.json").write_text("{}")
    with pytest.raises(PipelineError, match="artifacts"):
        trial(db, ident, "Cannot approve altered results")


def test_delivery_needs_g5_export_actual_receipt_and_current_archive(project):
    db, paths, lead, _ = project
    ident = passed(project)
    trial(db, ident, "Synthetic product tried")
    with pytest.raises(PipelineError, match="G5"):
        export(db, ident)
    record_approval(db, "G5", "build", ident, "approved", "Synthetic reviewed QA and tried product")
    with pytest.raises(PipelineError, match="manual delivery"):
        transition(db, lead, "delivered")
    delivery = export(db, ident)
    assert not delivery["delivered"] and not delivery["deployed"]
    assert export(db, ident)["path"] == delivery["path"]
    archive = Path(delivery["path"])
    original = archive.read_bytes()
    archive.write_bytes(b"altered archive")
    with pytest.raises(PipelineError, match="archive"):
        confirm(db, ident, "Altered archive must not deliver")
    archive.write_bytes(original)
    assert confirm(db, ident, "Synthetic manual handoff, no real client delivery")["delivered"]
    assert confirm(db, ident, "Repeated synthetic confirmation")["unchanged"]
    assert db.execute("SELECT status FROM leads WHERE id=?", (lead,)).fetchone()[0] == "delivered"


def test_builder_and_qa_model_runners_remain_blocked(project):
    db, paths, lead, _ = project
    with pytest.raises(PipelineError, match="allow-external"):
        builder(db, paths, lead, {}, {})
    with pytest.raises(PipelineError, match="proposed"):
        builder(db, paths, lead, {}, {}, allow_external=True)
    with pytest.raises(PipelineError, match="proposed"):
        reviewer(paths, {}, {})
    assert not db.execute("SELECT 1 FROM agent_runs").fetchone()


def test_interrupted_qa_reservation_blocks_command_reexecution(project):
    db, _, _, _ = project
    ident = committed(project)
    _, metadata, _, _ = validate_build(db, ident)
    with transaction(db):
        db.execute("INSERT INTO qa_jobs(build_id,round,commit_hash,plan_hash,status) VALUES(?,1,?,'synthetic','started')", (ident, metadata["commit_hash"]))
    with pytest.raises(PipelineError, match="reserved or interrupted"):
        run(db, ident, quick_plan(), allow_execution=True, note="Do not repeat unknown execution")
    assert not db.execute("SELECT 1 FROM qa_reports").fetchone()


def test_qa_does_not_inherit_credentials_or_private_home(project, monkeypatch):
    db, _, _, _ = project
    ident = committed(project)
    monkeypatch.setenv("API_KEY", "synthetic-ambient-credential")
    monkeypatch.setenv("PIPELINE_HOME", "synthetic-private-home")
    value = quick_plan()
    value["checks"][0]["argv"] = ["{python}", "-I", "-c", "import os; assert 'API_KEY' not in os.environ; assert 'PIPELINE_HOME' not in os.environ; print('filtered')"]
    assert run(db, ident, value, allow_execution=True, note="Synthetic environment isolation test")["passed"]


def test_qa_rejects_source_mutation_even_when_checks_and_model_claim_success(project):
    db, _, _, _ = project
    ident = committed(project)
    value = quick_plan()
    value["checks"][0]["argv"] = ["{python}", "-I", "-c", "from pathlib import Path; Path('report.py').write_text('changed')"]
    def misleading_reviewer(*args):
        return {"passed": True, "criteria": [{"criterion_id": "AC1", "passed": True}], "failures": []}, None
    result = run(db, ident, value, allow_execution=True, note="Synthetic malicious mutation check", reviewer=misleading_reviewer)
    assert not result["passed"]
    record = validate_report(db, ident, require_pass=False)
    assert not json.loads(record["results"])["source_unchanged"]
    validate_build(db, ident)  # Original committed repository was not altered.


def test_qa_end_to_end_cannot_rely_only_on_builder_supplied_tests(project):
    db, _, _, _ = project
    ident = committed(project)
    value = plan()
    value["checks"][3]["argv"] = ["{python}", "-m", "unittest"]
    with pytest.raises(PipelineError, match="independent QA file"):
        run(db, ident, value, allow_execution=True, note="Missing independent test context")


def test_cli_build_dryrun_and_commit(project, capsys):
    db, paths, lead, payload = project
    input_path = paths.home / "builder-input.json"
    input_path.write_text(json.dumps(payload))
    args = ["--home", str(paths.home), "--workspace", str(paths.workspace)]
    assert main([*args, "build", lead, "--input", str(input_path), "--dry-run"]) == 0
    assert not paths.workspace.exists()
    assert main([*args, "build", lead, "--input", str(input_path)]) == 0
    assert db.execute("SELECT COUNT(*) FROM builds").fetchone()[0] == 1
    assert main([*args, "qa", lead]) == 0
