import json
from pathlib import Path
import subprocess
import sys

import pytest
import yaml

from core.orchestrator.assist import apply, prepare, status
from core.orchestrator.cli import main
from core.orchestrator.config import ROOT, Paths, PipelineError
from core.orchestrator.database import transaction
from core.orchestrator.workflow import record_approval, suppress
from core.reporting.metrics import period, snapshot
from core.reporting.portability import preflight, smoke
from core.reporting.supervisor import health, render_brief, save, validate_review
from core.research.leads import scout, qualify


END = "2030-01-08T00:00:00+00:00"


def lead(db, ident, state="new"):
    db.execute("INSERT INTO leads(id,company,domain,status,created_at) VALUES(?,?,?,?,?)", (ident, "Synthetic", ident + ".test", state, "2030-01-01 00:00:00"))


def event(db, ident, old, new, at):
    db.execute("INSERT INTO audit_events(action,entity_id,details,created_at) VALUES('transition',?,?,?)", (ident, json.dumps({"from": old, "to": new}), at))


def reply(db, ident, who, classification, at):
    db.execute("INSERT INTO replies(id,lead_id,classification,received_at,raw_body) VALUES(?,?,?,?,?)", (ident, who, classification, at, "Synthetic"))
    db.execute("INSERT INTO inbox_messages(id,message_key,content_hash,normalized,source,reply_id,disposition,reason) VALUES(?,?,?,?,?,?,'linked','Synthetic')", (ident, ident, ident, "{}", "synthetic", ident))


def model_run(db, ident, *, agent="qualifier", outcome="completed", charged=100, reserved=100, estimated=0, cost=None, currency=None, provenance=True, context=10000, output_hash=None, at="2030-01-07T12:00:00+00:00"):
    db.execute("INSERT INTO agent_runs(id,agent,project,runner,model,outcome,started_at) VALUES(?,?,'a','synthetic','synthetic-model',?,?)", (ident, agent, outcome, at))
    db.execute("INSERT INTO token_ledger(run_id,input_tokens,output_tokens,reserved_tokens,charged_tokens,estimated,settled,cost) VALUES(?,60,40,?,?,?,1,?)", (ident, reserved, charged, estimated, cost))
    if provenance:
        db.execute("INSERT INTO run_context(run_id,tier,workflow,agent_version,context_bytes,output_hash,cost_currency) VALUES(?,'deep','stella-outreach','0.1.0',?,?,?)", (ident, context, output_hash, currency))


def test_funnel_preserves_reached_stages_and_uses_unique_contacted_reply_cohort(db):
    with transaction(db):
        lead(db, "a", "suppressed")
        lead(db, "b", "sent")
        lead(db, "c", "closed_won")
        for ident in ("a", "b", "c"):
            db.execute("INSERT INTO emails(id,lead_id,kind,subject,body,status,sent_at) VALUES(?,?,'initial','Synthetic','Synthetic','sent',?)", (ident, ident, "2030-01-02T00:00:00+00:00" if ident != "c" else "2030-01-01T00:00:00+00:00"))
        event(db, "a", "researched", "qualified", "2030-01-02 01:00:00")
        event(db, "a", "replied", "interested", "2030-01-03 00:00:00")
        reply(db, "r1", "a", "question", "2030-01-03 00:00:00")
        reply(db, "r2", "a", "unsubscribe", "2030-01-04 00:00:00")
        reply(db, "r3", "b", "out_of_office", "2030-01-03 00:00:00")
        reply(db, "r4", "b", "hard_bounce", "2030-01-04 00:00:00")
        reply(db, "r5", "c", "question", "2030-01-03 00:00:00")
    data = snapshot(db, since="2030-01-02", as_of=END)
    assert data["funnel"]["reply_rate"]["contacted_cohort"] == 2
    assert data["funnel"]["reply_rate"]["unique_real_repliers"] == 1
    assert data["funnel"]["reply_rate"]["value"] == .5
    assert data["funnel"]["activity"]["qualified"] == 1
    assert data["funnel"]["activity"]["interested"] == 1
    assert data["funnel"]["ever_reached_before_cutoff"]["won"] == 0  # No invented history from a later current state.


def test_stage_times_include_only_recorded_completed_spans_and_unknown_current_age(db):
    with transaction(db):
        lead(db, "a", "email_drafted")
        event(db, "a", "new", "researched", "2030-01-01 01:00:00")
        event(db, "a", "researched", "qualified", "2030-01-01 03:00:00")
        event(db, "a", "qualified", "email_drafted", "2030-01-01 04:00:00")
        lead(db, "b", "suppressed")
    result = snapshot(db, as_of=END)["funnel"]
    assert result["time_per_stage"]["researched"]["mean_seconds"] == 7200
    assert next(r for r in result["state_ages"] if r["lead_id"] == "b")["seconds"] is None


def test_empty_reports_never_invent_reply_rates_cost_or_chat_token_usage(db):
    before = list(db.iterdump())
    value = snapshot(db, as_of=END)
    assert value["funnel"]["reply_rate"]["value"] is None
    assert value["tokens"]["totals"]["total_cost"] is None
    assert "Hosted chat usage" in value["tokens"]["usage_note"]
    assert list(db.iterdump()) == before


def test_usage_keeps_estimates_unknown_costs_and_historical_provenance_distinct(db):
    with transaction(db):
        model_run(db, "measured", cost=.2, currency="USD")
        model_run(db, "unknown", charged=500, reserved=500, estimated=1, provenance=False)
        model_run(db, "future", charged=999, at="2031-01-01T00:00:00+00:00")
    value = snapshot(db, as_of=END)["tokens"]
    assert value["totals"]["charged_tokens"] == 600
    assert value["totals"]["measured_tokens"] == 100
    assert value["totals"]["estimated_or_reserved_tokens"] == 500
    assert value["totals"]["total_cost"] is None and value["totals"]["known_cost_subtotals"] == {"USD": "0.2"}
    assert value["unrecorded_provenance_runs"] == 1
    assert any(r["tier"] is None and r["workflow"] is None for r in value["groups"])


def test_cost_per_outcome_needs_complete_same_currency_and_known_workflow(db):
    with transaction(db):
        lead(db, "a", "qualified")
        event(db, "a", "researched", "qualified", "2030-01-02 00:00:00")
        model_run(db, "one", cost=.2, currency="USD")
        model_run(db, "two", cost=.3, currency="USD")
    result = snapshot(db, as_of=END)["tokens"]
    assert result["cost_per_outcome"]["qualified"]["amount"] == "0.5"
    with transaction(db):
        model_run(db, "mixed", cost=.4, currency="GBP")
    assert snapshot(db, as_of=END)["tokens"]["cost_per_outcome"]["qualified"]["amount"] is None


def test_supervisor_flags_budget_failures_loops_context_and_never_changes_gates(db):
    with transaction(db):
        lead(db, "a", "qualified")
        event(db, "a", "new", "qualified", "2030-01-01 00:00:00")
        for n, size in enumerate((10000, 15000, 40000)):
            model_run(db, f"run{n}", outcome="runner_failed", context=size, output_hash="synthetic-repeat")
        model_run(db, "over", charged=200, reserved=100)
    before = list(db.iterdump())
    metrics = snapshot(db, as_of=END, limits={"run": 100, "project": 500, "day": 500, "week": 500})
    result = health(db, metrics)
    for key in ("work.stuck", "runs.failures", "runs.over_reservation", "runs.repeated_output", "runs.context_growth"):
        assert key in result["facts"]
    assert result["gaps"] and any(r["severity"] == "critical" for r in result["alerts"])
    assert list(db.iterdump()) == before


@pytest.mark.parametrize("kwargs", [{"since": "2030-01-09", "as_of": END}, {"until": "2031-01-01", "as_of": END}, {"since": "2030-01-01T12:00:00", "as_of": END}])
def test_invalid_or_ambiguous_time_windows_are_refused(kwargs):
    with pytest.raises(PipelineError):
        period(**kwargs)


def test_private_brief_is_idempotent_escaped_and_has_no_dryrun_writes(db, paths):
    report = snapshot(db, as_of=END)
    assessment = health(db, report)
    assessment["summary"] = '![untrusted](https://untrusted.invalid)'
    assert "\\![" not in render_brief(report, assessment)  # Markdown brackets are escaped separately.
    before = list(db.iterdump())
    save(db, "weekly", report, assessment, dry_run=True)
    assert list(db.iterdump()) == before and not (paths.home / "reports").exists()
    first = save(db, "weekly", report, assessment)
    assert save(db, "weekly", report, assessment)["id"] == first["id"]
    assert db.execute("SELECT COUNT(*) FROM report_snapshots").fetchone()[0] == 1
    Path(first["path"]).write_text("altered")
    with pytest.raises(PipelineError, match="changed"):
        save(db, "weekly", report, assessment)


def test_supervisor_cannot_invent_metrics_or_actions():
    value = {"summary": "Synthetic", "alerts": [{"severity": "warning", "message": "Synthetic", "metric_ids": ["invented"]}], "gaps": [], "decision_reasons": ["Synthetic"]}
    with pytest.raises(PipelineError, match="unrecorded"):
        validate_review(value, {})


@pytest.fixture
def chat(db, paths):
    settings = yaml.safe_load((ROOT / "config/stella.yaml").read_text())
    settings.update(json.loads((ROOT / "agents/outreach_writer/evals/cases.json").read_text())["sender"])
    settings["niche"] = "Synthetic test niche"
    (paths.home / "config").mkdir()
    (paths.home / "config/stella.yaml").write_text(yaml.safe_dump(settings))
    base = json.loads((ROOT / "agents/qualifier/evals/cases.json").read_text())["base"]
    return db, paths, settings, base


def test_chat_scout_and_qualification_need_no_background_model_and_cannot_approve_g1(chat):
    db, paths, settings, base = chat
    packet = prepare(db, "scout", operator_snapshots=True)
    result = apply(db, paths, packet["packet_id"], base["bundle"])
    assert not result["human_approval_recorded"] and result["model_calls"] == 0
    lead_id = result["result"]["results"][0]["id"]
    next_batch = prepare(db, "scout", operator_snapshots=True)
    assert next_batch["packet_id"] != packet["packet_id"]
    assert apply(db, paths, next_batch["packet_id"], base["bundle"])["result"]["results"][0]["result"] == "duplicate"
    qualification = prepare(db, "qualify", lead_id=lead_id)
    apply(db, paths, qualification["packet_id"], base["assessment"])
    assert not db.execute("SELECT 1 FROM agent_runs").fetchone()
    assert not db.execute("SELECT 1 FROM approvals").fetchone()
    with pytest.raises(PipelineError, match="G1"):
        prepare(db, "draft", lead_id=lead_id)
    assert status(db, settings)["next"][0]["next_action"] == "human_G1"


def test_new_process_resumes_saved_target_and_pending_task_without_chat_history(chat):
    db, paths, settings, base = chat
    intake = prepare(db, "scout", operator_snapshots=True)
    result = apply(db, paths, intake["packet_id"], base["bundle"])
    lead_id = result["result"]["results"][0]["id"]
    pending = prepare(db, "qualify", lead_id=lead_id)
    fresh = subprocess.run([sys.executable, "-m", "core", "--home", str(paths.home), "--workspace", str(paths.workspace), "assist"],
                           cwd=ROOT, capture_output=True, text=True, encoding="utf-8", check=True)
    resumed = json.loads(fresh.stdout)
    assert resumed["saved_target"]["niche"] == settings["niche"]
    assert resumed["next"][0] == {"lead_id": lead_id, "state": "new", "next_action": "qualify"}
    assert pending["packet_id"] in {p["packet_id"] for p in resumed["pending_chat_tasks"]}
    assert not resumed["background_runner_required"]
    assert not db.execute("SELECT 1 FROM approvals").fetchone()


def test_chat_draft_after_actual_simulated_human_review_keeps_g2_pending_and_dedupes(chat):
    db, paths, settings, base = chat
    lead_id = scout(db, base["bundle"], settings)["results"][0]["id"]
    qualify(db, {lead_id: base["assessment"]}, settings, yaml.safe_load((ROOT / "workflows/stella-outreach/offers.yaml").read_text(encoding="utf-8")))
    record_approval(db, "G1", "lead", lead_id, "approved", "Synthetic explicit human review")
    packet = prepare(db, "draft", lead_id=lead_id)
    payload = json.loads(Path(packet["path"]).read_text())["task"]["template"]
    wrong = {**payload, "lead_id": "another-lead"}
    with pytest.raises(PipelineError, match="another lead"):
        apply(db, paths, packet["packet_id"], wrong)
    result = apply(db, paths, packet["packet_id"], payload)
    assert apply(db, paths, packet["packet_id"], payload)["unchanged"]
    assert db.execute("SELECT COUNT(*) FROM emails").fetchone()[0] == 1
    assert not db.execute("SELECT 1 FROM approvals WHERE gate='G2'").fetchone()
    assert not result["human_approval_recorded"]
    changed = {**payload, "subject": "A different result"}
    with pytest.raises(PipelineError, match="different result"):
        apply(db, paths, packet["packet_id"], changed)


def test_chat_rejects_stale_task_and_wrong_lead_and_suppression(chat):
    db, paths, settings, base = chat
    lead_id = scout(db, base["bundle"], settings)["results"][0]["id"]
    task = prepare(db, "qualify", lead_id=lead_id)
    with transaction(db):
        db.execute("UPDATE research_sources SET content_hash='changed' WHERE lead_id=?", (lead_id,))
    with pytest.raises(PipelineError, match="context changed"):
        apply(db, paths, task["packet_id"], base["assessment"])
    suppress(db, "example.test", "Synthetic stop")
    with pytest.raises(PipelineError, match="Suppressed"):
        prepare(db, "qualify", lead_id=lead_id)


def test_chat_preparation_dryrun_and_missing_niche_do_not_require_sender_credentials(chat):
    db, paths, settings, base = chat
    settings.update(contact_email=None, postal_address=None)
    (paths.home / "config/stella.yaml").write_text(yaml.safe_dump(settings))
    before = list(db.iterdump())
    assert prepare(db, "scout", dry_run=True)["model_calls"] == 0
    assert list(db.iterdump()) == before and not (paths.home / "chat").exists()
    assert not status(db, settings)["background_runner_required"]
    settings["niche"] = None
    assert status(db, settings)["next"][0]["missing_information"] == ["niche"]


def test_chat_discoveries_require_independent_fetch_not_model_supplied_quotes(chat, monkeypatch):
    db, paths, settings, base = chat
    task = prepare(db, "scout")
    with pytest.raises(PipelineError, match="independent"):
        apply(db, paths, task["packet_id"], base["bundle"])
    class UnsupportingPublicCapture:
        def __init__(self, cache):
            pass
        def fetch(self, url, **kwargs):
            return {"url": url, "final_url": url, "text": "Official page without the model's claimed buying signal.", "captured_at": "2030-01-01T00:00:00+00:00", "provenance": "public_fetch"}
    monkeypatch.setattr("core.orchestrator.assist.PublicFetcher", UnsupportingPublicCapture)
    result = apply(db, paths, task["packet_id"], base["bundle"], fetch=True)
    assert result["result"]["results"][0]["result"] == "unverified_signal"
    assert not db.execute("SELECT 1 FROM leads").fetchone()


def test_cli_new_folder_explains_chat_setup_without_initializing(paths, capsys):
    assert main(["--home", str(paths.home), "--workspace", str(paths.workspace), "assist"]) == 0
    assert not json.loads(capsys.readouterr().out)["background_runner_required"]
    assert not paths.home.exists()


def test_clone_inside_default_work_folder_chooses_separate_safe_project_default(tmp_path, monkeypatch):
    monkeypatch.delenv("PIPELINE_HOME", raising=False)
    monkeypatch.delenv("PIPELINE_WORKSPACE", raising=False)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    engine = tmp_path / "work" / "pipeline-engine"
    paths = Paths.resolve(root=engine)
    assert paths.workspace == tmp_path / "pipeline-projects"
    assert not paths.workspace.exists() and not paths.home.exists()
    with pytest.raises(PipelineError, match="separate"):
        Paths.resolve(workspace=tmp_path / "work", root=engine)


def test_cli_report_dryrun_is_readonly_and_markdown_is_plain(db, paths, capsys):
    args = ["--home", str(paths.home), "--workspace", str(paths.workspace), "report", "weekly", "--as-of", END]
    before = list(db.iterdump())
    assert main([*args, "--dry-run", "--save"]) == 0
    assert list(db.iterdump()) == before
    capsys.readouterr()
    assert main([*args, "--format", "markdown"]) == 0
    assert capsys.readouterr().out.startswith("# Private pipeline brief")


def test_background_two_runner_preflight_fails_before_any_paid_call(db, paths, monkeypatch):
    calls = []
    monkeypatch.setattr("core.reporting.portability.dispatch", lambda *a, **k: calls.append(k))
    result = preflight({"runners": {}}, {})
    assert result["chat_mode"] and result["live_cross_runner_acceptance"] == "not_run"
    assert smoke(db, paths, {}, {}, dry_run=True)["model_calls"] == 0
    with pytest.raises(PipelineError, match="Not enough"):
        smoke(db, paths, {}, {}, allow_external=True, minimum=2)
    assert calls == []


def test_two_ready_test_adapters_receive_same_schema_without_claiming_fresh_machine(db, paths, monkeypatch):
    class TestAdapter:
        capabilities = {"structured_output"}
        def __init__(self, name, settings):
            self.name = name
        def ready(self):
            return self.name + "-synthetic-executable"
    monkeypatch.setattr("core.reporting.portability.CLIAdapter", TestAdapter)
    calls = []
    def fake_dispatch(*a, **kw):
        calls.append(kw)
        return {"synthetic": True, "run_id": "test-" + str(len(calls))}
    monkeypatch.setattr("core.reporting.portability.dispatch", fake_dispatch)
    models = {"verified_at": "synthetic", "tiers": {"fast": {"one": "model-one", "two": "model-two"}}, "runners": {"one": {"quota_tokens": 10}, "two": {"quota_tokens": 10}}}
    result = smoke(db, paths, models, {k: 100 for k in ("run", "project", "day", "week")}, allow_external=True)
    assert calls[0]["schema"] == calls[1]["schema"] and calls[0]["spec"] == calls[1]["spec"]
    assert not result["fresh_machine_verified"]


def test_chat_build_keeps_unknown_hosted_model_honest_without_claiming_human_authorship(db, paths, monkeypatch):
    from core.builds.synthetic import accepted, manifest
    from core.builds.service import validate_build
    from core.builds.runner import reviewer
    lead_id, spec_id, _ = accepted(db, paths)
    task = prepare(db, "build", lead_id=lead_id)
    result = apply(db, paths, task["packet_id"], manifest(lead_id, spec_id))
    row, metadata, _, spec = validate_build(db, result["result"]["build_id"])
    assert metadata["builder_runner"] == "current_chat" and metadata["builder_model"] == "unreported"
    assert not db.execute("SELECT 1 FROM agent_runs").fetchone()
    monkeypatch.setattr("core.builds.runner.available", lambda *args: {"tier": "code"})
    callback = reviewer(paths, {}, {})
    with pytest.raises(PipelineError, match="independence cannot be attested"):
        callback(db, row, metadata, spec, {})
