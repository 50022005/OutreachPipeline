from collections import Counter, defaultdict
from datetime import timedelta
import json

from core.builds.contracts import array, obj
from core.orchestrator.config import ROOT, PipelineError, load_yaml
from core.orchestrator.database import transaction
from core.orchestrator.workflow import audit
from core.outreach.drafts import home_of
from core.reporting.metrics import moment, token_rows
from core.solution.contracts import TEXT
from core.solution.documents import md
from core.solution.validation import digest


REFERENCE = array(TEXT, 1, 20)
SUPERVISOR = obj({"summary": TEXT,
    "alerts": array(obj({"severity": {"enum": ["info", "warning", "critical"]}, "message": TEXT, "metric_ids": REFERENCE}), 0, 20),
    "gaps": array(obj({"task": TEXT, "reason": TEXT, "metric_ids": REFERENCE}), 0, 10), "decision_reasons": array(TEXT, 1, 10)})


def backlog(db):
    counts = Counter()
    for kind, gate, query in (
        ("lead", "G1", "SELECT id,revision FROM leads WHERE status='qualified'"),
        ("email", "G2", "SELECT id,revision FROM emails WHERE kind!='reply' AND status IN ('draft','rejected')"),
        ("email", "G3", "SELECT id,revision FROM emails WHERE kind='reply' AND status IN ('draft','rejected')"),
        ("spec", "G4", "SELECT id,revision FROM specs WHERE status IN ('draft','rejected') AND version=(SELECT MAX(s.version) FROM specs s WHERE s.lead_id=specs.lead_id)"),
        ("build", "G5", "SELECT b.id,b.revision FROM builds b JOIN leads l ON l.id=b.lead_id WHERE l.status='qa_passed'"),
    ):
        for row in db.execute(query):
            last = db.execute("SELECT decision,revision FROM approvals WHERE gate=? AND entity_type=? AND entity_id=? ORDER BY id DESC LIMIT 1", (gate, kind, row["id"])).fetchone()
            label = "pending" if not last or last["revision"] != row["revision"] else last["decision"]
            counts[f"{gate}.{label}"] += 1
    return {"counts": dict(counts), "meaning": "Latest recorded decision/revision only; current content approval validity is rechecked by action services, not by this metadata report"}


def health(db, report, *, stuck_hours=48):
    if not isinstance(stuck_hours, int) or not 1 <= stuck_hours <= 8760:
        raise PipelineError("Stuck threshold must be 1–8760 hours")
    facts, alerts, gaps = {}, [], []
    def add(code, value, severity, message):
        facts[code] = value
        alerts.append({"severity": severity, "message": message, "metric_ids": [code]})
    waiting = backlog(db)
    facts["gates"] = waiting
    pending = sum(v for k, v in waiting["counts"].items() if k.endswith(".pending"))
    if pending:
        add("gates.pending", pending, "info", f"{pending} records await a recorded human gate decision; no approval is implied.")
    for level, value in report["budgets"].items():
        facts[f"budget.{level}"] = value
        if value["state"] in {"warning", "at_cap"}:
            alerts.append({"severity": "critical" if value["state"] == "at_cap" else "warning", "message": f"{level} token charges are {value['state']}; review existing limits, never raise them automatically.", "metric_ids": [f"budget.{level}"]})
    stuck = [r for r in report["funnel"]["state_ages"] if r["seconds"] is not None and r["seconds"] >= stuck_hours * 3600 and r["state"] not in {"suppressed", "rejected", "closed_won", "closed_no_reply", "delivered"}]
    if stuck:
        add("work.stuck", {"count": len(stuck), "sample": stuck[:20]}, "warning", f"{len(stuck)} leads have recorded stage age of at least {stuck_hours} hours; waiting on a human gate can be legitimate.")
    now = moment(report["as_of"])
    rows = token_rows(db, now, now - timedelta(days=7))
    failures = Counter(r["agent"] for r in rows if r["outcome"] in {"runner_failed", "invalid_output"})
    if failures:
        add("runs.failures", dict(failures), "warning", f"{sum(failures.values())} failed model attempts were recorded in the last seven days.")
    overruns = [r["id"] for r in token_rows(db, now) if r["charged_tokens"] is not None and r["charged_tokens"] > r["reserved_tokens"]]
    if overruns:
        add("runs.over_reservation", overruns[:20], "critical", "A runner exceeded its reservation; the existing dispatch halt requires human investigation.")
    repeats, sizes = defaultdict(list), defaultdict(list)
    for row in rows:
        if row["output_hash"]:
            repeats[(row["agent"], row["project"], row["output_hash"])].append(row["id"])
        if row["context_bytes"] is not None:
            sizes[(row["agent"], row["project"])].append(row["context_bytes"])
    repeated = [{"agent": key[0], "project": key[1], "count": len(ids), "run_ids": ids[:10]} for key, ids in repeats.items() if len(ids) >= 3]
    if repeated:
        add("runs.repeated_output", repeated[:20], "warning", "Repeated identical validated outputs may indicate a loop; repetition alone does not prove a fault.")
    growth = [{"agent": key[0], "project": key[1], "first_bytes": values[0], "last_bytes": values[-1]} for key, values in sizes.items() if len(values) >= 2 and values[-1] >= max(30000, 2 * values[0])]
    if growth:
        add("runs.context_growth", growth[:20], "warning", "Some staged contexts doubled and reached at least 30 KB; consider reviewed summaries.")
    for agent, count in failures.items():
        if count >= 3:
            gaps.append({"task": f"Review recurring {agent} failures", "reason": "Three or more failed attempts; investigate evidence before proposing redesign or a new role", "metric_ids": ["runs.failures"]})
    unknown_usage = report["tokens"]["totals"]["estimated_or_reserved_tokens"]
    if unknown_usage:
        add("runs.retained_estimate", unknown_usage, "info", "Unknown/unsettled usage retains conservative token charges; it is not measured consumption.")
    for key, value in report["funnel"]["activity"].items():
        facts[f"funnel.{key}"] = value
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='gmail_sends'").fetchone():
        pending_gmail = [r["id"] for r in db.execute("SELECT id FROM gmail_sends WHERE status IN ('dispatching','uncertain')")]
        exception_gmail = [r["id"] for r in db.execute("SELECT id FROM gmail_sends WHERE status='sent' AND finalized=0")]
        if pending_gmail:
            add("gmail.unresolved_delivery", pending_gmail[:20], "critical", "Reconcile Gmail delivery before doing anything that could resend these emails. Do not retry the connector call.")
        if exception_gmail:
            add("gmail.policy_exception", exception_gmail[:20], "critical", "Gmail confirmed delivery but workflow state could not be finalized. Inspect the retained receipt and policy exception; no approval or suppression was overridden.")
    facts["usage.hosted_chat"] = "Not metered by this local ledger; no per-chat token/cost or hard ceiling is claimed"
    return {"summary": f"{len(alerts)} operating alerts; {pending} pending recorded gate decisions. Human-led chat mode needs no background model setup.",
            "alerts": alerts, "gaps": gaps, "decision_reasons": ["Derived from stored operational metadata; no rule, approval, budget, or agent state was changed"], "facts": facts}


def render_brief(report, assessment):
    counts = report["funnel"]["activity"]
    rate = report["funnel"]["reply_rate"]
    lines = ["# Private pipeline brief", "", "As of " + report["as_of"], "",
             "Activity interval (UTC): " + str(report["interval"]["since"] or "all recorded history") + " to " + report["interval"]["until_exclusive"] + " (exclusive).", "",
             "Activity: " + ", ".join(f"{name} {counts[name]}" for name in ("scouted", "qualified", "approved", "sent", "replied", "quoted", "delivered", "won")) + ".",
             "Reply rate: " + (f"{rate['unique_real_repliers']}/{rate['contacted_cohort']} ({rate['value']:.1%})" if rate["value"] is not None else "unknown — no contacted cohort") + ".", "",
             md(assessment["summary"]), ""]
    for alert in assessment["alerts"][:10]:
        lines.append(f"- {md(alert['severity'])}: {md(alert['message'])}")
    if len(assessment["alerts"]) > 10:
        lines.append(f"- {len(assessment['alerts']) - 10} more alerts in the full JSON snapshot.")
    lines += ["", "Model token charges: " + str(report["tokens"]["totals"]["charged_tokens"]) + "; measured tokens: " + str(report["tokens"]["totals"]["measured_tokens"]) + ".",
              "Unknown cost runs: " + str(report["tokens"]["totals"]["unknown_cost_runs"]) + ". Hosted chat usage/cost is not available locally.",
              "Approval validity, sends, source changes, and builds still require their action-service checks. This brief authorizes no action.", ""]
    return "\n".join(lines)


def save(db, kind, report, assessment, *, dry_run=False):
    content = {"report": report, "assessment": assessment}
    ident = "report-" + digest(content)[:24]
    folder = home_of(db) / "reports" / ident
    files = {"brief.md": render_brief(report, assessment), "snapshot.json": json.dumps(content, indent=2) + "\n"}
    if not dry_run:
        with transaction(db):
            if folder.is_symlink() or not folder.resolve().is_relative_to(home_of(db)):
                raise PipelineError("Report path escapes private state")
            folder.mkdir(parents=True, exist_ok=True)
            for name, text in files.items():
                path = folder / name
                if path.is_symlink() or path.exists() and path.read_text(encoding="utf-8") != text:
                    raise PipelineError("Report artifacts changed; preserve them for review")
                if not path.exists():
                    path.write_text(text, encoding="utf-8", newline="\n")
            exists = db.execute("SELECT 1 FROM report_snapshots WHERE id=?", (ident,)).fetchone()
            if not exists:
                db.execute("INSERT INTO report_snapshots(id,kind,payload,files) VALUES(?,?,?,?)", (ident, kind, json.dumps(content), json.dumps(files)))
                audit(db, "private_report_saved", ident, {"kind": kind})
    return {"id": ident, "path": str(folder / "brief.md"), "dry_run": dry_run}


def model_review(db, paths, assessment, models, budgets, *, allow_external=False):
    # Supervisor has its own schema and read-only aggregate inputs; reuse the router directly.
    from core.router.dispatch import dispatch
    from core.runners.adapters import CLIAdapter
    import uuid
    if not allow_external:
        raise PipelineError("Optional supervisor model requires --allow-external")
    entry = next(a for a in load_yaml(ROOT / "registry.yaml")["agents"] if a["name"] == "supervisor")
    if entry["status"] != "active" or not models.get("verified_at"):
        raise PipelineError("Supervisor remains proposed or model mappings unverified; deterministic briefs need no model")
    data = json.dumps(assessment)
    if len(data.encode()) > 60000:
        raise PipelineError("Supervisor aggregates exceed staged input allowance")
    folder = paths.home / "inputs" / ("supervisor-" + uuid.uuid4().hex)
    folder.mkdir(parents=True)
    file = folder / "task.json"
    file.write_text(data, encoding="utf-8")
    result = dispatch(db, agent="supervisor", project="reporting", spec=(ROOT / "agents/supervisor/AGENT.md").read_text(encoding="utf-8"), schema=SUPERVISOR,
        input_paths=[file], input_root=folder, tier=entry["tier"], models=models.get("tiers", {}), runners=[CLIAdapter(n, s) for n, s in models.get("runners", {}).items()],
        limits=budgets["tokens"], token_limit=entry["budget_tokens"], runs_root=paths.home / "runs", capabilities=["structured_output"], allow_external=True)
    value = json.loads(__import__("pathlib").Path(result["output_path"]).read_text(encoding="utf-8"))
    validate_review(value, assessment["facts"])
    return value


def validate_review(value, facts):
    from core.research.contracts import validate
    validate(value, SUPERVISOR)
    if any(ref not in facts for key in ("alerts", "gaps") for item in value[key] for ref in item["metric_ids"]):
        raise PipelineError("Supervisor narrative references an unrecorded metric")
