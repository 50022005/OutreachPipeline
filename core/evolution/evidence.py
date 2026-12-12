from datetime import datetime, timezone
import json

from core.orchestrator.config import ROOT, PipelineError, load_yaml, private_file
from core.orchestrator.database import transaction
from core.orchestrator.workflow import audit
from core.outreach.drafts import home_of
from core.solution.documents import md
from core.solution.validation import digest
from core.builds.repository import linked
from core.evolution.contracts import RETROSPECTIVE, validate


def collect(db, limit=30):
    if not 1 <= limit <= 100:
        raise PipelineError("Evidence limit must be between 1 and 100")
    evidence = {}
    queries = {
        "edit": "SELECT * FROM email_edits ORDER BY id DESC LIMIT ?",
        "approval": "SELECT * FROM approvals ORDER BY id DESC LIMIT ?",
        "qa": "SELECT q.*,e.results FROM qa_reports q LEFT JOIN qa_executions e ON e.report_id=q.id ORDER BY q.rowid DESC LIMIT ?",
        "run": "SELECT a.*,t.input_tokens,t.output_tokens,t.charged_tokens,t.estimated,t.cost FROM agent_runs a LEFT JOIN token_ledger t ON t.run_id=a.id ORDER BY a.rowid DESC LIMIT ?",
        "outcome": "SELECT id,status,score FROM leads ORDER BY rowid DESC LIMIT ?",
        "spec": "SELECT s.id,s.lead_id,s.version,d.payload,d.change_reason FROM specs s JOIN spec_documents d ON d.spec_id=s.id WHERE s.version>1 ORDER BY s.rowid DESC LIMIT ?",
    }
    for kind, query in queries.items():
        for row in db.execute(query, (limit,)):
            item = dict(row)
            if kind == "spec":
                prior = db.execute("SELECT d.payload FROM specs s JOIN spec_documents d ON d.spec_id=s.id WHERE s.lead_id=? AND s.version=?", (item["lead_id"], item["version"] - 1)).fetchone()
                item["before_payload"] = prior["payload"] if prior else None
            # Private evidence remains in private state. Long bodies are explicitly truncated.
            item = {k: v[:3000] + " [TRUNCATED]" if isinstance(v, str) and len(v) > 3000 else v for k, v in item.items()}
            evidence[f"{kind}:{item['id']}"] = item
    encoded = json.dumps(evidence)
    if len(encoded.encode()) > 60000:
        raise PipelineError("Evidence exceeds the staged allowance; lower --limit")
    return evidence


def retrospective(db, payload=None, *, limit=30, dry_run=False):
    evidence = collect(db, limit)
    if payload is None:
        return {"evidence": evidence, "private": True, "due": due(db), "model_calls": 0, "dry_run": dry_run}
    check_retrospective(payload, evidence)
    ident = "retro-" + digest({"evidence": evidence, "payload": payload})[:24]
    date = datetime.now(timezone.utc).date().isoformat()
    folder = private_file(home_of(db), f"retros/{date}-{ident}")
    lines = ["# Private retrospective", "", "Root causes below are hypotheses, not established facts. Do not copy private evidence into shared knowledge.", ""]
    for item in payload["findings"]:
        lines += ["- Observation: " + md(item["observation"]), "  Root-cause hypothesis: " + md(item["root_cause_hypothesis"]), "  Evidence: " + ", ".join(item["evidence_ids"])]
    for item in payload["hypotheses"]:
        lines += ["- Proposed change: " + md(item["change"]), "  Metric: " + md(item["metric"]), "  Evidence: " + ", ".join(item["evidence_ids"])]
    files = {"retrospective.md": "\n".join(lines) + "\n", "evidence.json": json.dumps(evidence, indent=2) + "\n", "payload.json": json.dumps(payload, indent=2) + "\n"}
    if not dry_run:
        with transaction(db):
            existing = db.execute("SELECT * FROM retrospectives WHERE id=?", (ident,)).fetchone()
            if not existing:
                cursor = db.execute("SELECT COALESCE(MAX(id),0) FROM audit_events").fetchone()[0]
                db.execute("INSERT INTO retrospectives(id,evidence,payload,files,audit_cursor) VALUES(?,?,?,?,?)", (ident, json.dumps(evidence), json.dumps(payload), json.dumps(files), cursor))
                audit(db, "private_retrospective_created", ident, {"evidence_count": len(evidence)})
            folder.mkdir(parents=True, exist_ok=True)
            for name, content in files.items():
                path = folder / name
                if linked(path):
                    raise PipelineError("Linked retrospective artifacts are prohibited")
                if path.exists() and path.read_text(encoding="utf-8") != content:
                    raise PipelineError("Retrospective artifact changed; preserve it for human review")
                if not path.exists():
                    path.write_text(content, encoding="utf-8", newline="\n")
    return {"id": ident, "path": str(folder / "retrospective.md"), "private": True, "dry_run": dry_run}


def check_retrospective(payload, evidence):
    validate(payload, RETROSPECTIVE)
    refs = [ref for key in ("findings", "hypotheses") for item in payload[key] for ref in item["evidence_ids"]]
    if any(ref not in evidence for ref in refs):
        raise PipelineError("Retrospective findings/hypotheses require current captured evidence IDs")


def due(db):
    path = home_of(db) / "config/improvement.yaml"
    config = load_yaml(path if path.is_file() else ROOT / "config/improvement.yaml")
    if any(isinstance(config.get(k), bool) or not isinstance(config.get(k), int) or config[k] <= 0 for k in ("cycle_days", "completed_items")):
        raise PipelineError("Retrospective cycle_days and completed_items must be positive integers")
    latest = db.execute("SELECT created_at,audit_cursor FROM retrospectives ORDER BY rowid DESC LIMIT 1").fetchone()
    if not latest:
        return {"due": True, "reason": "No retrospective recorded; manual invocation only"}
    then = datetime.fromisoformat(latest["created_at"]).replace(tzinfo=timezone.utc)
    completed = {row["entity_id"] for row in db.execute("SELECT entity_id,details FROM audit_events WHERE id>? AND action='transition'", (latest["audit_cursor"],)) if json.loads(row["details"]).get("to") in {"delivered", "closed_won"}}
    return {"due": (datetime.now(timezone.utc) - then).days >= config["cycle_days"] or len(completed) >= config["completed_items"],
            "completed_since_review": len(completed), "reason": "Cycle eligibility only; no scheduled or model execution"}
