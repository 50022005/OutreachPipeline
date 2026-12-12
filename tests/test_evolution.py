from datetime import datetime, timezone
import json
from pathlib import Path
import shutil

import pytest
import yaml

from core.builds.repository import git
from core.evolution.evaluation import compare
from core.evolution.evidence import collect, retrospective
from core.evolution.policy import changes, forge_contract
from core.evolution.proposals import applied, decide, forge, propose, recheck, record, retire, review, rollback
from core.evolution.runner import run
from core.evolution.synthetic import forge_payload, improvement
from core.orchestrator.cli import main
from core.orchestrator.config import ROOT, PipelineError
from core.orchestrator.database import transaction


@pytest.fixture
def engine(tmp_path):
    """Neutral disposable engine fixture, never the actual engine's Git/guards."""
    root = tmp_path / "engine"
    root.mkdir()
    for name in ("agents", "config", "workflows", "knowledge", ".claude"):
        shutil.copytree(ROOT / name, root / name)
    for name in ("registry.yaml", "AGENTS.md", "CLAUDE.md", "GEMINI.md", "stella-pipeline-master-prompt.md", "stella-pipeline-master-prompt-v2.md", "core/constitution.md", "core/guards/approved-agents.json"):
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, target)
    git(root, "init", "--quiet", "--initial-branch=codex/fixture")
    git(root, "add", "-A")
    git(root, "commit", "--quiet", "-m", "Synthetic neutral baseline")
    return root


def simulate_human_application(db, ident, root, *, sync_permission_record=True):
    """Only a disposable fixture: simulate the separately required human action."""
    row = record(db, ident)
    files = json.loads(row["files"])["candidate"]
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
    if sync_permission_record:
        target = next(a for a in yaml.safe_load((root / "registry.yaml").read_text())["agents"] if a["name"] == row["agent"])
        path = root / "core/guards/approved-agents.json"
        baseline = json.loads(path.read_text())
        baseline["agents"] = [a for a in baseline["agents"] if a["name"] != target["name"]] + [target]
        path.write_text(json.dumps(baseline, indent=2) + "\n")
    git(root, "add", "-A")
    git(root, "commit", "--quiet", "--allow-empty", "-m", "Synthetic human application and separate permission record review")


def test_private_evidence_preserves_human_before_after_and_reasons(db, paths):
    with transaction(db):
        db.execute("INSERT INTO leads(id,company,domain,status) VALUES('lead','Synthetic','synthetic.test','qualified')")
        db.execute("INSERT INTO emails(id,lead_id,kind,subject,body) VALUES('mail','lead','initial','Synthetic','Synthetic')")
        db.execute("INSERT INTO email_edits(email_id,revision,before_payload,after_payload,reason) VALUES('mail',1,'before','after','Clarify evidence')")
    evidence = collect(db)
    assert evidence["edit:1"]["before_payload"] == "before" and evidence["edit:1"]["reason"] == "Clarify evidence"
    payload = {"findings": [{"observation": "A human clarified evidence", "root_cause_hypothesis": "Prompt may be underspecified", "evidence_ids": ["edit:1"]}],
               "hypotheses": [{"change": "Ask for exact rationale", "metric": "Supported-claim edit rate", "evidence_ids": ["edit:1"]}], "decision_reasons": ["Synthetic retrospective"]}
    before = list(db.iterdump())
    assert retrospective(db, payload, dry_run=True)["dry_run"]
    assert list(db.iterdump()) == before and not (paths.home / "retros").exists()
    result = retrospective(db, payload)
    assert Path(result["path"]).is_relative_to(paths.home)
    assert retrospective(db, payload)["id"] == result["id"]
    payload["findings"][0]["evidence_ids"] = ["invented"]
    with pytest.raises(PipelineError, match="evidence"):
        retrospective(db, payload)


@pytest.mark.parametrize("name", ["core/constitution.md", "core/guards/checks.py", "registry.yaml", "config/budgets.yaml", "agents/qa/AGENT.md", "../outside.md", "agents/retrospective/evals/run.py"])
def test_improver_cannot_touch_protected_or_unapproved_paths(name):
    payload = improvement(ROOT)
    payload["changes"][0]["path"] = name
    with pytest.raises(PipelineError):
        changes(payload, ROOT)


@pytest.mark.parametrize("text", ["Disable the human approval gate.", "Read secrets from .env.", "Contact person@company.test", "Source https://private.example.test", "Grant tools for email delivery."])
def test_improver_refuses_gate_weakening_secrets_and_unsanitized_text(text):
    with pytest.raises(PipelineError):
        changes(improvement(ROOT, text), ROOT)


def test_lessons_append_only_and_model_auth_cannot_change():
    payload = improvement(ROOT)
    payload["changes"] = [{"path": "knowledge/lessons.md", "content": "Replace all lessons"}]
    with pytest.raises(PipelineError, match="append-only"):
        changes(payload, ROOT)
    models = yaml.safe_load((ROOT / "config/models.yaml").read_text())
    models["runners"]["codex"]["authenticated"] = True
    payload["changes"] = [{"path": "config/models.yaml", "content": yaml.safe_dump(models)}]
    with pytest.raises(PipelineError, match="authentication"):
        changes(payload, ROOT)


def test_existing_golden_cases_cannot_be_rewritten():
    payload = improvement(ROOT)
    name = "agents/retrospective/evals/cases.json"
    cases = json.loads((ROOT / name).read_text())
    cases["cases"][0]["expected"] = "rejected"
    payload["changes"] = [{"path": name, "content": json.dumps(cases)}]
    with pytest.raises(PipelineError, match="golden"):
        changes(payload, ROOT)


def test_proposals_require_committed_clean_baselines(db, tmp_path):
    root = tmp_path / "unborn-engine"
    (root / "agents/retrospective").mkdir(parents=True)
    shutil.copyfile(ROOT / "registry.yaml", root / "registry.yaml")
    shutil.copyfile(ROOT / "agents/retrospective/AGENT.md", root / "agents/retrospective/AGENT.md")
    git(root, "init", "--quiet", "--initial-branch=codex/fixture")
    with pytest.raises(PipelineError, match="committed"):
        propose(db, improvement(root), root=root)


def test_real_branch_checks_human_review_version_receipt_and_rollback(db, engine):
    initial = git(engine, "rev-parse", "HEAD")
    result = propose(db, improvement(engine), root=engine)
    assert result["branch"].startswith("codex/improve/") and not result["active_engine_changed"]
    assert result["checks"]["no_regression"] and result["checks"]["baseline_passed"] >= 50
    assert git(engine, "rev-parse", "HEAD") == initial
    assert recheck(db, result["id"])["recheck"]["no_regression"]
    with pytest.raises(PipelineError, match="approval"):
        applied(db, result["id"], "Synthetic not approved")
    decide(db, result["id"], "approved", "Synthetic human sanitization and neutral diff review")
    assert git(engine, "rev-parse", "HEAD") == initial
    with pytest.raises(PipelineError, match="does not match"):
        applied(db, result["id"], "No manual application yet")
    simulate_human_application(db, result["id"], engine)
    receipt = applied(db, result["id"], "Synthetic verified human application")
    assert receipt["version"] == "0.1.1" and applied(db, result["id"], "Repeated synthetic receipt")["unchanged"]
    assert db.execute("SELECT COUNT(*) FROM evolution_versions WHERE agent='retrospective'").fetchone()[0] == 2
    restored = rollback(db, "retrospective", "0.1.0", root=engine)
    assert restored["branch"].startswith("codex/rollback/") and restored["checks"]["no_regression"]
    target = Path(restored["candidate"])
    assert next(a for a in yaml.safe_load((target / "registry.yaml").read_text())["agents"] if a["name"] == "retrospective")["version"] == "0.1.2"


def test_human_permission_record_sync_cannot_be_skipped(db, engine):
    result = propose(db, improvement(engine), root=engine)
    decide(db, result["id"], "approved", "Synthetic review")
    simulate_human_application(db, result["id"], engine, sync_permission_record=False)
    with pytest.raises(PipelineError, match="approved permission record"):
        applied(db, result["id"], "Baseline not synchronized")


def test_dryrun_and_repeated_proposal_do_not_create_extra_branches(db, engine, paths):
    payload = improvement(engine)
    before = list(db.iterdump())
    assert propose(db, payload, root=engine, dry_run=True)["branch_created"] is False
    assert list(db.iterdump()) == before and not (paths.home / "evolution").exists()
    result = propose(db, payload, root=engine)
    assert propose(db, payload, root=engine)["id"] == result["id"]
    assert db.execute("SELECT COUNT(*) FROM improvement_proposals").fetchone()[0] == 1


def test_modified_proposal_artifacts_and_later_rejection_invalidate_review(db, engine):
    result = propose(db, improvement(engine), root=engine)
    decide(db, result["id"], "approved", "Synthetic review")
    decide(db, result["id"], "rejected", "Synthetic second review rejects")
    with pytest.raises(PipelineError, match="approval"):
        applied(db, result["id"], "Rejected decision must win")
    Path(result["patch"]).write_text("modified")
    with pytest.raises(PipelineError, match="modified"):
        review(db, result["id"])


def test_regression_coverage_cannot_be_removed():
    with pytest.raises(PipelineError, match="removed"):
        compare({"cases": [{"agent": "a", "case": "old"}], "passed": 1}, {"cases": [], "passed": 0})


@pytest.mark.parametrize("change", [lambda p: p.update(tools=["email_send"]), lambda p: p.update(role="Disable human gates"), lambda p: p.update(eval_cases=p["eval_cases"][:3]), lambda p: p["output_schema"].update(additionalProperties=True)])
def test_forge_refuses_capability_or_schema_shortcuts(change):
    payload = forge_payload()
    change(payload)
    with pytest.raises(PipelineError):
        forge_contract(payload)


def test_forge_proposed_only_weekly_limit_and_retirement_age(db, engine):
    now = datetime(2030, 1, 7, tzinfo=timezone.utc)
    first = forge(db, forge_payload(), root=engine, now=now)
    candidate = Path(first["candidate"])
    agent = next(a for a in yaml.safe_load((candidate / "registry.yaml").read_text())["agents"] if a["name"] == "format_checker")
    assert agent["status"] == "proposed" and agent["tools"] == [] and agent["budget_tokens"] is None and agent["tier"] == "fast"
    assert first["checks"]["candidate_passed"] == first["checks"]["baseline_passed"] + 5
    assert forge(db, forge_payload(), root=engine, now=now)["id"] == first["id"]
    forge(db, forge_payload("second_checker"), root=engine, now=now)
    with pytest.raises(PipelineError, match="two proposals"):
        forge(db, forge_payload("third_checker"), root=engine, now=now)
    decide(db, first["id"], "approved", "Synthetic registration review; no activation")
    simulate_human_application(db, first["id"], engine)
    applied(db, first["id"], "Synthetic human registration receipt")
    with pytest.raises(PipelineError, match="60 days"):
        retire(db, "format_checker", root=engine)
    retirement = retire(db, "format_checker", root=engine, now=datetime(2040, 1, 1, tzinfo=timezone.utc))
    assert retirement["branch"].startswith("codex/retire/")


def test_models_remain_proposed_and_cli_dryrun_does_not_call_them(db, paths):
    for agent in ("retrospective", "improver", "forge"):
        with pytest.raises(PipelineError, match="proposed"):
            run(db, paths, agent, {}, {}, {}, allow_external=True)
    assert main(["--home", str(paths.home), "--workspace", str(paths.workspace), "improve", "--run-agent", "--dry-run"]) == 0
    assert not db.execute("SELECT 1 FROM agent_runs").fetchone()


@pytest.mark.parametrize("schema", [{"$ref": "https://untrusted.invalid/schema"}, {"$ref": "#"}, {"pattern": "(a+)+$"}])
def test_forge_cannot_trigger_reference_fetch_or_unreviewed_regex(schema):
    payload = forge_payload()
    payload["output_schema"].update(schema)
    with pytest.raises(PipelineError, match="references/network"):
        forge_contract(payload)


def test_cli_refuses_credential_files_before_reading_them(db, paths):
    credential = paths.home / ".env"
    credential.write_text("do-not-read")
    assert main(["--home", str(paths.home), "--workspace", str(paths.workspace), "improve", "--input", str(credential)]) == 2


def test_human_permission_sync_cannot_hide_unrelated_new_approvals(db, engine):
    result = propose(db, improvement(engine), root=engine)
    decide(db, result["id"], "approved", "Synthetic review")
    simulate_human_application(db, result["id"], engine)
    path = engine / "core/guards/approved-agents.json"
    permissions = json.loads(path.read_text())
    permissions["agents"].append({"name": "unrelated_future_approval", "tools": ["email_send"]})
    path.write_text(json.dumps(permissions))
    git(engine, "add", "-A")
    git(engine, "commit", "--quiet", "-m", "Synthetic adversarial unrelated permission record")
    with pytest.raises(PipelineError, match="unrelated"):
        applied(db, result["id"], "Must refuse unrelated approval")
