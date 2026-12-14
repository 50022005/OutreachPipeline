import argparse
from contextlib import closing
import json
from pathlib import Path
import shutil
import sqlite3
import sys

import yaml

from adapters.render import render
from core.guards.checks import check
from core.ledger.budgets import validate_limits
from core.orchestrator.config import ROOT, Paths, PipelineError, load_yaml
from core.orchestrator.database import SCHEMA_VERSION, connect, migrate
from core.orchestrator.workflow import confirm_manual_send, entity, record_approval, sendable, suppress, transition
from core.runners.adapters import CLIAdapter, discover
from core.research.contracts import ASSESSMENTS, INTAKE, read_json
from core.research.leads import decide_lead, qualify, review_leads, scout
from core.research.pages import PublicFetcher, public_url
from core.research.stages import preview, run_qualifier, run_scout
from core.outreach.contracts import DRAFT, DRAFTS
from core.outreach.drafts import review_emails, save_draft, template
from core.outreach.delivery import check_confirmation, export, schedule, utc
from core.outreach.runner import run_writer
from core.inbox.ingest import import_file, import_maildir, list_replies, triage_reply
from core.inbox.polling import poll
from core.inbox.responses import RESPONSE, response_template, review_responses, save_response
from core.inbox.runner import run_triage
from core.inbox.triage import CLASSES, RESPONDABLE
from core.solution.contracts import SPEC
from core.solution.service import review as review_specs, save as save_spec, template as spec_template
from core.solution.handoff import accept as accept_spec, confirm_quoted, export_quote
from core.solution.runner import run_architect
from core.builds.contracts import BUILD, PLAN
from core.builds.service import build as commit_build, latest as latest_build, review as review_build
from core.builds.qa import run as run_qa
from core.builds.delivery import trial as record_trial, export as export_delivery, confirm as confirm_delivery
from core.builds.runner import builder as run_builder, reviewer as qa_reviewer
from core.evolution.contracts import FORGE, IMPROVEMENT, RETROSPECTIVE
from core.evolution.evidence import retrospective
from core.evolution.proposals import applied as record_evolution_applied, decide as decide_evolution, forge, propose, recheck as recheck_evolution, retire, review as review_evolution, rollback
from core.evolution.runner import run as run_evolution_agent
from core.orchestrator.assist import status as assist_status, prepare as prepare_assist, apply as apply_assist, SCHEMAS as ASSIST_SCHEMAS
from core.reporting.metrics import snapshot as reporting_snapshot
from core.reporting.supervisor import health as supervisor_health, render_brief, save as save_report, model_review as supervisor_model_review
from core.reporting.portability import preflight as portability_preflight, smoke as portability_smoke


def configuration(paths, name):
    override = paths.home / "config" / name
    return load_yaml(override if override.exists() else ROOT / "config" / name)


def initialize(paths, dry_run=False):
    if dry_run:
        return {"dry_run": True, "home": str(paths.home), "workspace": str(paths.workspace)}
    paths.home.mkdir(parents=True, exist_ok=True, mode=0o700)
    paths.workspace.mkdir(parents=True, exist_ok=True)
    for name in ("config", "logs", "runs", "inputs", "leads", "cache", "retros", "exports"):
        (paths.home / name).mkdir(exist_ok=True, mode=0o700)
    env_path = paths.home / ".env"
    if not env_path.exists():
        with env_path.open("x", encoding="utf-8") as target:
            target.write((ROOT / ".env.example").read_text(encoding="utf-8"))
    for name in ("models.yaml", "budgets.yaml", "stella.yaml", "inbox.yaml", "solution.yaml", "improvement.yaml"):
        target = paths.home / "config" / name
        if not target.exists():
            shutil.copyfile(ROOT / "config" / name, target)
    migrate(paths.db)
    detected = discover()
    (paths.home / "runners.detected.yaml").write_text(yaml.safe_dump(detected), encoding="utf-8")
    return {"initialized": True, "home": str(paths.home), "workspace": str(paths.workspace), "doctor": doctor(paths)}


def doctor(paths):
    result = {"home": str(paths.home), "workspace": str(paths.workspace), "runners": discover(), "warnings": []}
    if not paths.db.exists():
        raise PipelineError("Database missing; run pipeline init first")
    with closing(connect(paths.db, readonly=True)) as db:
        integrity = db.execute("PRAGMA integrity_check").fetchone()[0]
        if integrity != "ok" or db.execute("PRAGMA foreign_key_check").fetchone():
            raise PipelineError("Database integrity check failed")
        if db.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION:
            raise PipelineError("Database migration required; run pipeline init")
        result["database"] = "ok"
    render(check=True)
    check()
    result["generated_instructions"] = "ok"
    budgets = configuration(paths, "budgets.yaml")
    try:
        validate_limits(budgets.get("tokens", {}))
    except PipelineError as exc:
        result["warnings"].append(str(exc))
    models = configuration(paths, "models.yaml")
    if not models.get("verified_at"):
        result["warnings"].append("Optional background model mapping unverified; current-chat assistance needs no model mapping")
    for name, settings in models.get("runners", {}).items():
        try:
            CLIAdapter(name, settings).ready()
        except PipelineError as exc:
            result["warnings"].append(str(exc))
    stella = configuration(paths, "stella.yaml")
    missing = [name for name in ("contact_email", "website", "postal_address", "niche") if not stella.get(name)]
    if missing:
        result["warnings"].append("Outreach configuration missing: " + ", ".join(missing))
    if stella.get("external_operations_enabled") or stella.get("outbound_mode") != "manual_export":
        raise PipelineError("This build only supports disabled outbound operations and manual export mode")
    for name, maximum in (("max_new_per_day", 20), ("max_followups", 3)):
        value = stella.get(name)
        if isinstance(value, bool) or not isinstance(value, int) or not 0 < value <= maximum:
            raise PipelineError(f"Invalid {name}; agent configuration cannot raise caps")
    if not isinstance(stella.get("followup_spacing_days"), int) or stella["followup_spacing_days"] < 4:
        raise PipelineError("Follow-up spacing cannot be below four days")
    result["outbound"] = "disabled"
    result["gmail_connector"] = {"execution": "current_chat_only", "requires_selected_email_approval": True, "guide": "docs/gmail-connector.md"}
    result["interaction"] = {"default": "current_chat_assistance", "separate_model_runner_required": False, "guide": "docs/chat-workflow.md"}
    result["status"] = "ready_with_configuration_pending" if result["warnings"] else "ready"
    return result


def smoke(paths, allow_external, dry_run=False, *, names=None, minimum=1):
    with closing(connect(paths.db)) as db:
        return portability_smoke(db, paths, configuration(paths, "models.yaml"), configuration(paths, "budgets.yaml").get("tokens", {}), allow_external=allow_external, names=names, minimum=minimum, dry_run=dry_run)




def parser():
    root = argparse.ArgumentParser(prog="pipeline", description="Portable, approval-gated workflow and lead engine")
    root.add_argument("--home", help="Private state directory outside engine")
    root.add_argument("--workspace", help="Separate project repository directory")
    commands = root.add_subparsers(dest="command", required=True)
    for name in ("init", "doctor", "render", "guard", "review", "suppress", "transition", "report", "scout", "qualify", "research", "run", "eval", "draft", "send", "schedule", "replies", "spec", "build", "qa", "retrospective", "improve", "forge", "rollback", "assist", "gmail", "supervise"):
        sub = commands.add_parser(name)
        sub.add_argument("--dry-run", action="store_true")
        if name == "doctor":
            sub.add_argument("--smoke", action="store_true")
            sub.add_argument("--allow-external", action="store_true")
            sub.add_argument("--runner", action="append")
            sub.add_argument("--require-runners", type=int, default=1)
        elif name == "render":
            sub.add_argument("--check", action="store_true")
        elif name == "guard":
            sub.add_argument("--staged", action="store_true")
            sub.add_argument("--base-ref")
            sub.add_argument("--human-approved", action="store_true", help="Human-only review assertion; CI must enforce identity")
        elif name == "review":
            sub.add_argument("gate", choices=["G1", "G2", "G3", "G4", "G5", "leads", "emails", "replies", "specs", "builds"])
            sub.add_argument("entity", nargs="?", choices=["lead", "email", "spec", "build"])
            sub.add_argument("id", nargs="?")
            sub.add_argument("--lead-id")
            sub.add_argument("--email-id")
            sub.add_argument("--reply-id")
            sub.add_argument("--spec-id")
            sub.add_argument("--build-id")
            sub.add_argument("--tried", action="store_true", help="Attest an actual human product check of the tested build")
            sub.add_argument("--edit-file", help="One structured draft JSON; requires --email-id and a human --note")
            sub.add_argument("--limit", type=int, default=20)
            sub.add_argument("--decision", choices=["approved", "rejected"])
            sub.add_argument("--note")
        elif name == "suppress":
            sub.add_argument("contact")
            sub.add_argument("--reason", required=True)
        elif name == "transition":
            sub.add_argument("id")
            sub.add_argument("target")
        elif name in {"retrospective", "improve", "forge", "rollback"}:
            sub.add_argument("--engine", help="Editable committed engine checkout; installed assets are not a working repository")
            sub.add_argument("--note")
            if name == "rollback":
                sub.add_argument("agent")
                sub.add_argument("version")
            else:
                sub.add_argument("--input", help="Typed proposal/retrospective JSON")
                sub.add_argument("--run-agent", action="store_true")
                sub.add_argument("--task", help="Explicitly staged compact task JSON for an optional approved model")
                sub.add_argument("--allow-external", action="store_true")
                if name == "retrospective":
                    sub.add_argument("--limit", type=int, default=30)
                else:
                    sub.add_argument("--proposal-id")
                    sub.add_argument("--check", action="store_true")
                    sub.add_argument("--decision", choices=["approved", "rejected"])
                    sub.add_argument("--record-applied", action="store_true")
                    if name == "forge":
                        sub.add_argument("--retire", metavar="AGENT")
        elif name in {"build", "qa"}:
            sub.add_argument("lead_id")
            sub.add_argument("--note")
            sub.add_argument("--run-agent", action="store_true")
            sub.add_argument("--allow-external", action="store_true")
            if name == "build":
                mode = sub.add_mutually_exclusive_group()
                mode.add_argument("--input", help="Typed Builder file manifest; code is committed, never executed")
                mode.add_argument("--export", action="store_true", help="Export G5-approved source for manual delivery")
                mode.add_argument("--confirm-delivered", action="store_true", help="Record actual manual delivery")
                sub.add_argument("--reason", help="Human reason for a failed-QA repair")
            else:
                sub.add_argument("--plan", help="Human-reviewed QA argv/check mapping JSON")
                sub.add_argument("--allow-execution", action="store_true", help="Explicitly allow execution of reviewed project checks")
        elif name == "report":
            sub.add_argument("kind", choices=["tokens", "funnel", "daily", "weekly", "supervisor", "portability"])
            sub.add_argument("--since")
            sub.add_argument("--until")
            sub.add_argument("--as-of")
            sub.add_argument("--stuck-hours", type=int, default=48)
            sub.add_argument("--format", choices=["json", "markdown"], default="json")
            sub.add_argument("--save", action="store_true")
            sub.add_argument("--run-agent", action="store_true")
            sub.add_argument("--allow-external", action="store_true")
        elif name == "gmail":
            sub.add_argument("action", choices=["prepare", "begin", "reported", "complete", "uncertain", "status"])
            sub.add_argument("--email-id")
            sub.add_argument("--send-id")
            sub.add_argument("--account", help="Email returned by the connected Gmail get_profile tool")
            sub.add_argument("--input", help="Private JSON capture of Gmail read_email full result")
            sub.add_argument("--allow-external", action="store_true")
        elif name == "supervise":
            sub.add_argument("gate", choices=["G1", "G2", "G3", "G4", "G5"])
            sub.add_argument("id")
        elif name == "assist":
            sub.add_argument("--stage", choices=sorted(ASSIST_SCHEMAS))
            sub.add_argument("--lead-id")
            sub.add_argument("--reply-id")
            sub.add_argument("--packet-id")
            sub.add_argument("--input")
            sub.add_argument("--note")
            sub.add_argument("--fetch", action="store_true", help="Independently fetch public proof for chat-discovered candidates")
            sub.add_argument("--operator-snapshots", action="store_true", help="Only for explicitly supplied captured research, not model-invented snapshots")
        elif name in {"scout", "run"}:
            if name == "run":
                sub.add_argument("workflow", choices=["stella-outreach"])
            if name == "scout":
                mode = sub.add_mutually_exclusive_group(required=True)
                mode.add_argument("--input", help="JSON candidate bundle with attributed source snapshots")
                mode.add_argument("--query", help="Search through an approved web-capable model runner")
                sub.add_argument("--allow-external", action="store_true")
            else:
                sub.add_argument("--input", required=True, help="JSON candidate bundle with attributed source snapshots")
            sub.add_argument("--fetch", action="store_true", help="Read current public sources under robots policy")
            if name == "run":
                sub.add_argument("--assessments", help="JSON structured final assessments keyed by domain/lead ID")
        elif name == "qualify":
            sub.add_argument("--input", help="JSON structured final assessments keyed by domain/lead ID")
            sub.add_argument("--lead-id")
            sub.add_argument("--run-agent", action="store_true")
            sub.add_argument("--allow-external", action="store_true")
        elif name == "research":
            sub.add_argument("--url", action="append", required=True)
        elif name == "draft":
            sub.add_argument("--input", help="JSON object containing a drafts array")
            sub.add_argument("--lead-id")
            sub.add_argument("--followups", action="store_true", help="Also draft three follow-ups")
            sub.add_argument("--edit-reason", help="Human reason for replacing existing copy")
            sub.add_argument("--run-agent", action="store_true")
            sub.add_argument("--allow-external", action="store_true")
        elif name == "send":
            mode = sub.add_mutually_exclusive_group()
            mode.add_argument("--export", action="store_true", help="Export approved messages to a private CSV; never sends email")
            mode.add_argument("--confirm-sent", metavar="EMAIL_ID", help="Record a message the human has already sent manually")
            sub.add_argument("--email-id", action="append", help="Select a message for CSV export")
            sub.add_argument("--note", help="Human confirmation note")
            sub.add_argument("--message-id", help="Actual outgoing Message-ID, for verified thread correlation")
        elif name == "schedule":
            sub.add_argument("--lead-id")
        elif name == "replies":
            mode = sub.add_mutually_exclusive_group()
            mode.add_argument("--import", dest="imports", action="append", help="Selected RFC822 .eml file (repeatable)")
            mode.add_argument("--maildir", help="Read cur/new files without changing Maildir")
            mode.add_argument("--poll", action="store_true", help="Read configured IMAP mailbox with BODY.PEEK")
            mode.add_argument("--classify", choices=sorted(CLASSES), help="Human classification, needs --reply-id and --note")
            mode.add_argument("--draft", action="store_true", help="Draft a response to --reply-id")
            mode.add_argument("--run-agent", action="store_true", help="Opt-in approved-model classification of --reply-id")
            sub.add_argument("--reply-id")
            sub.add_argument("--note")
            sub.add_argument("--limit", type=int, default=20)
            sub.add_argument("--allow-external", action="store_true")
        elif name == "spec":
            sub.add_argument("lead_id")
            mode = sub.add_mutually_exclusive_group()
            mode.add_argument("--input", help="One typed specification JSON")
            mode.add_argument("--run-agent", action="store_true")
            mode.add_argument("--export", action="store_true", help="Export an approved client proposal for manual sharing")
            mode.add_argument("--confirm-quoted", action="store_true", help="Attest actual manual quote handoff")
            mode.add_argument("--accept", action="store_true", help="Record explicit client acceptance evidence")
            sub.add_argument("--spec-id")
            sub.add_argument("--reply-id")
            sub.add_argument("--quote-excerpt")
            sub.add_argument("--note")
            sub.add_argument("--reason", help="Human reason for a new specification version")
            sub.add_argument("--calculate-price", action="store_true", help="Calculate cents from explicit human rate/range and estimates")
            sub.add_argument("--allow-external", action="store_true")
    return root


def execute(args):
    if args.command == "eval":
        if args.dry_run:
            return {"dry_run": True, "mode": "deterministic_stage_contracts", "model_calls": 0}
        from core.research.evals import evaluate
        result = evaluate()
        from core.outreach.evals import evaluate as outreach_evaluate
        result["cases"].extend(outreach_evaluate())
        from core.inbox.evals import evaluate as inbox_evaluate
        result["cases"].extend(inbox_evaluate())
        from core.solution.evals import evaluate as solution_evaluate
        result["cases"].extend(solution_evaluate())
        from core.builds.evals import evaluate as build_evaluate
        result["cases"].extend(build_evaluate())
        from core.evolution.evals import evaluate as evolution_evaluate
        result["cases"].extend(evolution_evaluate())
        from core.reporting.evals import evaluate as supervisor_evaluate
        result["cases"].extend(supervisor_evaluate())
        result["total"] = len(result["cases"])
        result["passed"] = sum(case["passed"] for case in result["cases"])
        if result["passed"] != result["total"]:
            raise PipelineError("Deterministic stage eval regression; inspect fixture cases")
        registry = {a["name"]: a for a in load_yaml(ROOT / "registry.yaml")["agents"]}
        result["scores"] = [{"agent": name, "declared_tier": registry.get(name, {}).get("tier"),
                             "passed": sum(c["passed"] for c in result["cases"] if c["agent"] == name),
                             "total": sum(c["agent"] == name for c in result["cases"]),
                             "mode": "deterministic contracts; not a measured model/tier quality score"} for name in sorted({c["agent"] for c in result["cases"]})]
        return result
    if args.command == "render":
        return {"files": render(check=args.check or args.dry_run), "check": args.check or args.dry_run}
    if args.command == "guard":
        return check(staged=args.staged, base_ref=args.base_ref, human_approved=args.human_approved)
    paths = Paths.resolve(args.home, args.workspace)
    if args.command == "init":
        return initialize(paths, args.dry_run)
    if args.command == "doctor":
        result = doctor(paths)
        if args.smoke:
            result["smoke"] = smoke(paths, args.allow_external, args.dry_run, names=args.runner, minimum=args.require_runners)
        return result
    if args.command in {"gmail", "supervise"}:
        with closing(connect(paths.db, readonly=args.dry_run or args.command == "supervise" or args.action == "status")) as db:
            if db.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION:
                raise PipelineError("Run pipeline init to update private state")
            if args.command == "supervise":
                from core.reporting.review import review as supervise
                return supervise(db, args.gate, args.id)
            from core.outreach import gmail
            if args.action == "prepare":
                if not args.email_id or not args.account:
                    raise PipelineError("Gmail prepare needs --email-id and connected --account")
                return gmail.prepare(db, paths.home, args.email_id, args.account, dry_run=args.dry_run)
            if not args.send_id:
                raise PipelineError("This Gmail action needs --send-id")
            if args.action == "begin":
                return gmail.begin(db, args.send_id, args.account, allow_external=args.allow_external, dry_run=args.dry_run)
            if args.action == "reported":
                if not args.input:
                    raise PipelineError("Gmail reported needs --input capturing the actual connector send result")
                return gmail.reported(db, args.send_id, read_json(args.input, {"type": "object"}), dry_run=args.dry_run)
            if args.action == "complete":
                if not args.input:
                    raise PipelineError("Gmail complete needs --input with an independently read SENT message")
                return gmail.complete(db, args.send_id, read_json(args.input, {"type": "object"}), dry_run=args.dry_run)
            if args.action == "uncertain":
                return gmail.uncertain(db, args.send_id, dry_run=args.dry_run)
            return gmail.view(gmail.record(db, args.send_id))
    if args.command == "assist":
        if not paths.db.exists():
            return {"mode": "current_chat_assistance", "initialized": False, "next_action": "Run python -m core init to create private state; then continue the user's workflow", "background_runner_required": False}
        with closing(connect(paths.db, readonly=args.dry_run or not (args.stage or args.packet_id))) as db:
            if db.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION:
                raise PipelineError("Run pipeline init to update private state")
            if args.packet_id:
                if args.stage or not args.input:
                    raise PipelineError("Apply one packet using --packet-id and --input")
                selected = Path(args.input).resolve()
                if Path(args.input).is_symlink() or selected.suffix.lower() != ".json" or any(p.casefold().startswith(".env") for p in selected.parts):
                    raise PipelineError("Chat result must be a selected JSON file, never credentials")
                row = db.execute("SELECT stage FROM assist_packets WHERE id=?", (args.packet_id,)).fetchone()
                if not row:
                    raise PipelineError("Unknown chat packet")
                return apply_assist(db, paths, args.packet_id, read_json(selected, ASSIST_SCHEMAS[row["stage"]]), note=args.note, fetch=args.fetch, dry_run=args.dry_run)
            if args.input:
                raise PipelineError("Select --packet-id before applying input")
            if args.stage:
                return prepare_assist(db, args.stage, lead_id=args.lead_id, reply_id=args.reply_id, operator_snapshots=args.operator_snapshots, dry_run=args.dry_run)
            return assist_status(db, configuration(paths, "stella.yaml"))
    if args.command == "report":
        if args.kind == "portability":
            return portability_preflight(configuration(paths, "models.yaml"), configuration(paths, "budgets.yaml").get("tokens", {}))
        with closing(connect(paths.db, readonly=not args.save and not args.run_agent or args.dry_run)) as db:
            if db.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION:
                raise PipelineError("Run pipeline init for reporting migration")
            db.execute("BEGIN")
            try:
                result = reporting_snapshot(db, limits=configuration(paths, "budgets.yaml").get("tokens", {}), since=args.since, until=args.until, as_of=args.as_of, days=7 if args.kind == "weekly" else 1 if args.kind in {"daily", "supervisor"} else None)
                assessment = supervisor_health(db, result, stuck_hours=args.stuck_hours)
            finally:
                db.rollback()
            if args.run_agent and not args.dry_run:
                assessment["optional_model_narrative"] = supervisor_model_review(db, paths, assessment, configuration(paths, "models.yaml"), configuration(paths, "budgets.yaml"), allow_external=args.allow_external)
            saved = save_report(db, args.kind, result, assessment, dry_run=args.dry_run) if args.save else None
            if args.format == "markdown":
                return render_brief(result, assessment)
            if args.kind in {"funnel", "tokens"}:
                return {"as_of": result["as_of"], "interval": result["interval"], **result[args.kind], "saved": saved}
            return {"metrics": result, "assessment": assessment, "brief": render_brief(result, assessment), "saved": saved}
    if args.command in {"retrospective", "improve", "forge", "rollback"}:
        with closing(connect(paths.db, readonly=args.dry_run)) as db:
            if db.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION:
                raise PipelineError("Evolution migration required; run pipeline init")
            root = Path(args.engine).resolve() if args.engine else ROOT
            if args.command == "rollback":
                return rollback(db, args.agent, args.version, root=root, dry_run=args.dry_run)
            if args.input and args.run_agent:
                raise PipelineError("Select typed input or optional model execution")
            for selected in (args.input, args.task):
                resolved = Path(selected).resolve() if selected else None
                if selected and (Path(selected).is_symlink() or resolved.suffix.lower() != ".json" or any(p.casefold().startswith(".env") for p in resolved.parts)):
                    raise PipelineError("Evolution inputs must be explicitly staged JSON files, never credential files")
            if args.command != "retrospective" and args.proposal_id:
                if args.input or args.run_agent or args.task or args.command == "forge" and args.retire:
                    raise PipelineError("Proposal review cannot be combined with proposal creation")
                if args.record_applied:
                    if args.decision or args.check:
                        raise PipelineError("Record human application separately from decision/check")
                    return record_evolution_applied(db, args.proposal_id, args.note, dry_run=args.dry_run)
                if args.decision:
                    return decide_evolution(db, args.proposal_id, args.decision, args.note, dry_run=args.dry_run)
                if args.check:
                    return recheck_evolution(db, args.proposal_id, dry_run=args.dry_run)
                return review_evolution(db, args.proposal_id)
            if args.command != "retrospective" and (args.check or args.decision or args.record_applied):
                raise PipelineError("Select --proposal-id for review/check/application")
            if args.command == "forge" and args.retire:
                if args.input or args.run_agent:
                    raise PipelineError("Select retirement or new Forge input")
                return retire(db, args.retire, root=root, dry_run=args.dry_run)
            payload = None
            if args.run_agent:
                if args.dry_run:
                    return {"dry_run": True, "writes": False, "model_calls": 0}
                task = {"limit": args.limit} if args.command == "retrospective" else read_json(args.task, {"type": "object"}) if args.task else None
                if task is None:
                    raise PipelineError("Improver/Forge models need an explicitly staged --task JSON")
                agent = {"retrospective": "retrospective", "improve": "improver", "forge": "forge"}[args.command]
                payload = run_evolution_agent(db, paths, agent, task, configuration(paths, "models.yaml"), configuration(paths, "budgets.yaml"), allow_external=args.allow_external)
            elif args.input:
                payload = read_json(args.input, {"retrospective": RETROSPECTIVE, "improve": IMPROVEMENT, "forge": FORGE}[args.command])
            if args.command == "retrospective":
                return retrospective(db, payload, limit=args.limit, dry_run=args.dry_run)
            if payload is None:
                return {"proposals": [dict(r) for r in db.execute("SELECT id,agent,branch,status FROM improvement_proposals ORDER BY rowid DESC LIMIT 50")], "dry_run": args.dry_run}
            return (propose(db, payload, root=root, dry_run=args.dry_run) if args.command == "improve" else forge(db, payload, root=root, dry_run=args.dry_run))
    if args.command in {"build", "qa"} or (args.command == "review" and args.gate == "builds"):
        with closing(connect(paths.db, readonly=args.dry_run)) as db:
            if db.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION:
                raise PipelineError("Build migration required; run pipeline init")
            if args.command == "build":
                if args.run_agent and (args.input or args.export or args.confirm_delivered):
                    raise PipelineError("Select Builder runner or one import/delivery action")
                if args.export or args.confirm_delivered:
                    current = latest_build(db, args.lead_id)
                    return (export_delivery(db, current["id"], dry_run=args.dry_run) if args.export
                            else confirm_delivery(db, current["id"], args.note, dry_run=args.dry_run))
                provenance = None
                if args.run_agent:
                    if args.dry_run:
                        return {"dry_run": True, "model_calls": 0, "writes": False}
                    payload, provenance = run_builder(db, paths, args.lead_id, configuration(paths, "models.yaml"), configuration(paths, "budgets.yaml"), allow_external=args.allow_external)
                else:
                    payload = read_json(args.input, BUILD) if args.input else None
                return commit_build(db, paths, args.lead_id, payload, reason=args.reason, provenance=provenance, dry_run=args.dry_run)
            if args.command == "qa":
                current = latest_build(db, args.lead_id)
                if not args.plan:
                    if args.run_agent:
                        raise PipelineError("QA reviewer needs a reviewed --plan of actual executable checks")
                    return review_build(db, current["id"])
                reviewer = None
                if args.run_agent and not args.dry_run:
                    if not args.allow_external:
                        raise PipelineError("Independent QA model requires --allow-external")
                    reviewer = qa_reviewer(paths, configuration(paths, "models.yaml"), configuration(paths, "budgets.yaml"))
                return run_qa(db, current["id"], read_json(args.plan, PLAN), allow_execution=args.allow_execution, note=args.note, reviewer=reviewer, dry_run=args.dry_run)
            if not args.build_id or args.entity or args.id or args.edit_file:
                raise PipelineError("Use review builds --build-id <id>; code repairs use build --input")
            if args.tried:
                record_trial(db, args.build_id, args.note, dry_run=args.dry_run)
            if args.decision:
                if not args.note:
                    raise PipelineError("G5 decisions require a human --note")
                if not args.dry_run:
                    record_approval(db, "G5", "build", args.build_id, args.decision, args.note)
            return {**review_build(db, args.build_id), "dry_run": args.dry_run}
    if args.command == "spec" or (args.command == "review" and args.gate == "specs"):
        mutating = args.command == "spec" or bool(args.decision or args.edit_file)
        with closing(connect(paths.db, readonly=args.dry_run or not mutating)) as db:
            if db.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION:
                raise PipelineError("Solution migration required; run pipeline init")
            if args.command == "spec":
                if args.export or args.confirm_quoted or args.accept:
                    if not args.spec_id or entity(db, "spec", args.spec_id)["lead_id"] != args.lead_id:
                        raise PipelineError("Select the matching --spec-id for this lead")
                    if args.export:
                        return export_quote(db, args.spec_id, dry_run=args.dry_run)
                    if args.confirm_quoted:
                        return confirm_quoted(db, args.spec_id, args.note, dry_run=args.dry_run)
                    if not args.reply_id or not args.quote_excerpt:
                        raise PipelineError("Acceptance needs --reply-id and an exact --quote-excerpt")
                    return accept_spec(db, args.spec_id, args.reply_id, args.quote_excerpt, args.note, dry_run=args.dry_run)
                if args.run_agent:
                    if args.dry_run:
                        return {"dry_run": True, "model_calls": 0, "lead_id": args.lead_id}
                    payload = run_architect(db, paths, args.lead_id, configuration(paths, "models.yaml"), configuration(paths, "budgets.yaml"), allow_external=args.allow_external)
                elif args.input:
                    payload = read_json(args.input, SPEC)
                else:
                    existing = db.execute("SELECT d.payload FROM spec_documents d JOIN specs s ON s.id=d.spec_id WHERE s.lead_id=? ORDER BY s.version DESC LIMIT 1", (args.lead_id,)).fetchone()
                    payload = json.loads(existing["payload"]) if existing else spec_template(db, args.lead_id)
                if payload["lead_id"] != args.lead_id:
                    raise PipelineError("Specification input targets a different lead")
                return save_spec(db, payload, reason=args.reason, calculate=args.calculate_price, dry_run=args.dry_run)
            if args.entity or args.id:
                raise PipelineError("Use review specs --spec-id <id> or --lead-id <id>")
            if (args.edit_file or args.decision) and (not args.spec_id or not args.note):
                raise PipelineError("G4 edits/decisions require --spec-id and a human --note")
            selected = args.spec_id
            if args.edit_file:
                payload = read_json(args.edit_file, SPEC)
                if payload["lead_id"] != entity(db, "spec", selected)["lead_id"]:
                    raise PipelineError("Edited specification targets a different lead")
                revised = save_spec(db, payload, reason=args.note, dry_run=args.dry_run)
                if args.dry_run:
                    return {"dry_run": True, "spec": revised, "approval_recorded": False}
                selected = revised["id"]
            if args.decision and not args.dry_run:
                record_approval(db, "G4", "spec", selected, args.decision, args.note)
            return {**review_specs(db, lead_id=args.lead_id, spec_id=selected, limit=args.limit), "dry_run": args.dry_run}
    if args.command == "replies" or (args.command == "review" and args.gate == "replies"):
        settings = configuration(paths, "stella.yaml")
        mutating = (args.command == "replies" and bool(args.imports or args.maildir or args.poll or args.classify or args.draft or args.run_agent)
                    or args.command == "review" and bool(args.decision or args.edit_file))
        with closing(connect(paths.db, readonly=args.dry_run or not mutating)) as db:
            if db.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION:
                raise PipelineError("Inbox migration required; run pipeline init")
            if args.command == "replies":
                if args.imports:
                    if len(args.imports) > 50:
                        raise PipelineError("Import at most 50 selected messages per command")
                    return {"messages": [import_file(db, p, home=paths.home, settings=settings, dry_run=args.dry_run) for p in args.imports], "dry_run": args.dry_run}
                if args.maildir:
                    return {"messages": import_maildir(db, args.maildir, limit=args.limit, home=paths.home, settings=settings, dry_run=args.dry_run), "dry_run": args.dry_run}
                if args.poll:
                    return poll(db, paths, configuration(paths, "inbox.yaml"), settings, allow_external=args.allow_external, dry_run=args.dry_run)
                if args.classify or args.draft or args.run_agent:
                    if not args.reply_id:
                        raise PipelineError("Select one --reply-id")
                    if args.dry_run:
                        return {"dry_run": True, "reply_id": args.reply_id, "model_calls": 0, "writes": False}
                    if args.classify:
                        if not args.note:
                            raise PipelineError("Human classification requires a --note")
                        triage_reply(db, args.reply_id, args.classify, args.note)
                    generated_response = None
                    if args.run_agent:
                        decision = run_triage(db, paths, args.reply_id, configuration(paths, "models.yaml"), configuration(paths, "budgets.yaml"), allow_external=args.allow_external)
                        triage_reply(db, args.reply_id, decision["classification"], decision["summary"], actor="model")
                        generated_response = decision.get("response")
                    reply = db.execute("SELECT classification FROM replies WHERE id=?", (args.reply_id,)).fetchone()
                    result = {"reply_id": args.reply_id, "classification": reply["classification"] if reply else None}
                    if args.draft or reply and reply["classification"] in RESPONDABLE:
                        result["draft"] = save_response(db, generated_response or response_template(db, args.reply_id), settings, home=paths.home,
                                                        edit_reason=args.note if args.classify or args.draft else None)
                    return result
                return list_replies(db, reply_id=args.reply_id, limit=args.limit)
            if args.entity or args.id or (args.reply_id and args.email_id):
                raise PipelineError("Select a response using --reply-id or --email-id")
            if (args.edit_file or args.decision) and (not (args.email_id or args.reply_id) or not args.note):
                raise PipelineError("G3 decisions/edits need a selected response and a human --note")
            selected = args.email_id
            if args.reply_id:
                row = db.execute("SELECT email_id FROM reply_drafts WHERE reply_id=?", (args.reply_id,)).fetchone()
                selected = row["email_id"] if row else None
            if (args.edit_file or args.decision) and not selected:
                raise PipelineError("No response draft exists; use replies --draft --reply-id first")
            if args.edit_file:
                payload = read_json(args.edit_file, RESPONSE)
                row = db.execute("SELECT reply_id FROM reply_drafts WHERE email_id=?", (selected,)).fetchone()
                if not row or row["reply_id"] != payload["reply_id"]:
                    raise PipelineError("Edit must describe the selected response")
                result = save_response(db, payload, settings, home=paths.home, edit_reason=args.note, dry_run=args.dry_run)
                if args.dry_run:
                    return {"dry_run": True, "draft": result, "approval_recorded": False}
            if args.decision and not args.dry_run:
                record_approval(db, "G3", "email", selected, args.decision, args.note)
            return {**review_responses(db, reply_id=args.reply_id, email_id=args.email_id, limit=args.limit),
                    **list_replies(db, reply_id=args.reply_id, limit=args.limit), "dry_run": args.dry_run}
    if args.command in {"draft", "send", "schedule"} or (args.command == "review" and args.gate == "emails"):
        settings = configuration(paths, "stella.yaml")
        readonly = args.dry_run or (args.command == "review" and not args.decision and not args.edit_file)
        with closing(connect(paths.db, readonly=readonly)) as db:
            if db.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION:
                raise PipelineError("Outreach migration required; run pipeline init")
            if args.command == "draft":
                if bool(args.input) == bool(args.lead_id) or (args.input and args.run_agent):
                    raise PipelineError("Draft using either --input or --lead-id; --run-agent requires one lead")
                if args.input:
                    payloads = read_json(args.input, DRAFTS)["drafts"]
                elif args.run_agent:
                    if args.dry_run:
                        return {"dry_run": True, "model_calls": 0, "lead_id": args.lead_id}
                    payloads = [run_writer(db, paths, args.lead_id, settings, configuration(paths, "models.yaml"),
                                           configuration(paths, "budgets.yaml"), allow_external=args.allow_external)]
                else:
                    payloads = [template(db, args.lead_id)]
                if args.followups:
                    if args.input:
                        raise PipelineError("--followups applies to --lead-id drafting")
                    payloads += [template(db, args.lead_id, kind="followup", sequence=n, final_sequence=settings.get("max_followups", 3)) for n in range(1, settings.get("max_followups", 3) + 1)]
                return {"dry_run": args.dry_run, "drafts": [save_draft(db, p, settings, home=paths.home,
                        edit_reason=args.edit_reason, dry_run=args.dry_run) for p in payloads]}
            if args.command == "schedule":
                return schedule(db, settings, lead_id=args.lead_id, dry_run=args.dry_run)
            if args.command == "send":
                if args.confirm_sent:
                    if args.email_id or not args.note:
                        raise PipelineError("Confirmation needs --confirm-sent <id> and a human --note")
                    if args.dry_run:
                        email, lead = sendable(db, args.confirm_sent)
                        check_confirmation(db, email, lead, utc(), args.note)
                        return {"dry_run": True, "email_id": args.confirm_sent, "would_record_confirmation": True}
                    confirm_manual_send(db, args.confirm_sent, note=args.note, message_id=args.message_id)
                    return {"email_id": args.confirm_sent, "manual_send_confirmed": True}
                return export(db, settings, paths.home, email_ids=args.email_id, dry_run=args.dry_run)
            if args.entity or args.id:
                raise PipelineError("Use review emails --email-id <id>")
            if (args.decision or args.edit_file) and (not args.email_id or not args.note):
                raise PipelineError("Email review decisions/edits require --email-id and a human --note")
            if args.edit_file:
                payload = read_json(args.edit_file, DRAFT)
                original = entity(db, "email", args.email_id)
                if any(payload[k] != original[k] for k in ("lead_id", "kind", "sequence")):
                    raise PipelineError("Edit file must describe the selected email")
                result = save_draft(db, payload, settings, home=paths.home, edit_reason=args.note, dry_run=args.dry_run)
                if args.dry_run:
                    return {"dry_run": True, "draft": result, "approval_recorded": False}
            if args.decision and not args.dry_run:
                record_approval(db, "G2", "email", args.email_id, args.decision, args.note)
            return review_emails(db, args.email_id, limit=args.limit)
    if args.command in {"scout", "qualify", "research", "run"}:
        settings = configuration(paths, "stella.yaml")
        offers = load_yaml(ROOT / "workflows/stella-outreach/offers.yaml")
        if args.command == "research":
            urls = [public_url(url) for url in args.url]
            if len(urls) > 20:
                raise PipelineError("Research accepts at most 20 URLs")
            if args.dry_run:
                return {"dry_run": True, "urls": urls, "network_requests": 0}
            fetcher = PublicFetcher(paths.home / "cache")
            return {"sources": [fetcher.fetch(url) for url in urls]}
        readonly = args.dry_run
        with closing(connect(paths.db, readonly=readonly)) as db:
            if db.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION:
                raise PipelineError("Research migration required; run pipeline init")
            if args.command in {"scout", "run"}:
                if args.command == "scout" and args.query:
                    if args.dry_run:
                        return {"dry_run": True, "query": args.query, "model_calls": 0, "network_requests": 0}
                    if not args.fetch:
                        raise PipelineError("Query discovery requires --fetch to independently verify returned source quotes")
                    bundle = run_scout(db, paths, args.query, settings, configuration(paths, "models.yaml"),
                                       configuration(paths, "budgets.yaml"), allow_external=args.allow_external)
                    if bundle is None:
                        return {"results": [], "reasons": ["Scout returned no candidates"]}
                else:
                    bundle = read_json(args.input, INTAKE)
                if args.command == "run":
                    assessments = read_json(args.assessments, ASSESSMENTS)["assessments"] if args.assessments else {}
                    if args.dry_run:
                        return preview(db, bundle, assessments, settings, offers, fetch=args.fetch)
                fetcher = PublicFetcher(paths.home / "cache") if args.fetch and not args.dry_run else None
                intake = scout(db, bundle, settings, dry_run=args.dry_run, fetcher=fetcher)
                if args.command == "scout":
                    return intake
                decisions = []
                for item in intake["results"]:
                    if item["result"] == "new":
                        decisions.extend(qualify(db, assessments, settings, offers, home=paths.home, lead_id=item["id"])["results"])
                return {"scout": intake["results"], "qualification": decisions, "stopped_at": "G1"}
            assessments = read_json(args.input, ASSESSMENTS)["assessments"] if args.input else {}
            if not args.input and not args.run_agent:
                raise PipelineError("Qualification requires --input assessments.json or --run-agent --lead-id <id>")
            if args.run_agent:
                if args.input or not args.lead_id:
                    raise PipelineError("--run-agent requires one --lead-id and cannot be combined with --input")
                if args.dry_run:
                    return {"dry_run": True, "model_calls": 0, "lead_id": args.lead_id}
                assessment = run_qualifier(db, paths, args.lead_id, configuration(paths, "models.yaml"),
                                           configuration(paths, "budgets.yaml"), allow_external=args.allow_external)
                assessments = {args.lead_id: assessment}
            return qualify(db, assessments, settings, offers, home=paths.home, lead_id=args.lead_id, dry_run=args.dry_run)
    if args.command == "review" and args.gate == "leads":
        if args.entity or args.id:
            raise PipelineError("Use review leads --lead-id <id> to select a lead")
        if args.decision and (not args.lead_id or not args.note):
            raise PipelineError("A lead decision requires --lead-id and a human --note")
        with closing(connect(paths.db, readonly=not args.decision or args.dry_run)) as db:
            if args.decision and not args.dry_run:
                return decide_lead(db, args.lead_id, args.decision, args.note)
            return review_leads(db, lead_id=args.lead_id, limit=args.limit)
    if args.command == "review" and not all((args.entity, args.id, args.decision, args.note)):
        raise PipelineError("Gate review requires entity, id, --decision, and human --note")
    if args.dry_run:
        return {"dry_run": True, "command": args.command, "writes": False}
    with closing(connect(paths.db, readonly=args.command == "report")) as db:
        if args.command == "review":
            record_approval(db, args.gate, args.entity, args.id, args.decision, args.note)
        elif args.command == "suppress":
            suppress(db, args.contact, args.reason)
        elif args.command == "transition":
            transition(db, args.id, args.target)
    return {"ok": True, "command": args.command}


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        result = execute(args)
        print(result if args.command == "report" and args.format == "markdown" else json.dumps(result, indent=2))
        return 0
    except (PipelineError, sqlite3.Error, OSError, KeyError, TypeError) as exc:
        # Avoid leaking SQL values, credentials, or arbitrary subprocess errors.
        message = str(exc) if isinstance(exc, PipelineError) else f"{type(exc).__name__}; check configuration and private paths"
        print(f"pipeline: {message}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
