from copy import deepcopy
import hashlib
import json

from core.orchestrator.config import ROOT, PipelineError, load_yaml, private_file
from core.orchestrator.database import transaction
from core.orchestrator.workflow import (_transition, approved, audit, entity, latest_spec)
from core.outreach.contracts import identity, plain
from core.outreach.drafts import current_settings, home_of
from core.solution.contracts import SPEC, validate
from core.solution.documents import render
from core.solution.validation import configuration, digest, price, thread, thread_hash, validate_spec


def prepare(db, payload):
    checked = validate_spec(db, payload, configuration(db))
    try:
        footer = identity(current_settings(db))
    except PipelineError:
        footer = None
        checked["blockers"].append("Sender identity/contact/address is not configured")
    checked["bindings"]["identity"] = digest(footer)
    return checked, footer


def template(db, lead_id):
    entity(db, "lead", lead_id)
    match = db.execute("SELECT * FROM matches WHERE lead_id=? ORDER BY confidence DESC,id LIMIT 1", (lead_id,)).fetchone()
    evidence = db.execute("SELECT * FROM evidence WHERE lead_id=? ORDER BY id LIMIT 1", (lead_id,)).fetchone()
    if not match or not evidence:
        raise PipelineError("Interested lead needs its qualified problem, offer match, and evidence")
    offer = next(o for o in load_yaml(ROOT / "workflows/stella-outreach/offers.yaml")["offers"] if o["id"] == match["offer_id"])
    ref = {"kind": "evidence", "id": evidence["id"], "quote": evidence["quote"][:1000]}
    questions = [{"id": f"Q{index}", "question": "Confirm the required input: " + name.replace("_", " "), "blocking": True, "answer": None}
                 for index, name in enumerate(offer["required_inputs"], 1)]
    questions.append({"id": "Q-result", "question": "What exact sample input and expected result should define acceptance?", "blocking": True, "answer": None})
    return {"lead_id": lead_id, "offer_id": match["offer_id"], "decision": "draft",
            "decision_reasons": ["Provisional discovery draft; client details, architecture, estimates, and pricing need review."],
            "problem": {"text": match["problem_summary"], "references": [ref]},
            "goals": ["Agree a small, measurable outcome before implementation"],
            "in_scope": [{"id": "S1", "title": offer["deliverable"], "description": match["problem_summary"], "references": [deepcopy(ref)]}],
            "out_of_scope": ["Unapproved integrations, scope expansion, deployments, and third-party spending"],
            "assumptions": ["Scope is provisional until blocking client questions have attributed answers"],
            "client_questions": questions,
            "acceptance_criteria": [{"id": "AC1", "scope_id": "S1", "given": "An approved sample input and expected-output example",
                                      "when": "The agreed workflow runs", "then": "Results match the approved expected-output example"}],
            "architecture": {"stack": [], "data_model": "To be confirmed", "integrations": [], "hosting": "To be confirmed",
                             "auth": "To be confirmed", "secret_requirements": []}, "milestones": [],
            "quote": {"currency": configuration(db).get("currency", "USD"), "amount_cents": None,
                      "pricing_basis": "Pending human offer range, hourly rate, and milestone estimates",
                      "change_request_terms": "Extra scope requires a separately reviewed estimate and client acceptance before implementation."}}


def restore(db, spec_id):
    row = entity(db, "spec", spec_id)
    metadata = db.execute("SELECT files FROM spec_documents WHERE spec_id=?", (spec_id,)).fetchone()
    if not metadata:
        raise PipelineError("Specification has no managed document set")
    root = private_file(home_of(db), row["path"])
    for name, content in json.loads(metadata["files"]).items():
        if name not in {"scope.md", "acceptance_criteria.md", "architecture.md", "plan.md", "quote.md", "client_questions.md", "build_prompt.md", "client_proposal.md", "payload.json", "thread_snapshot.json"}:
            raise PipelineError("Unknown specification artefact name")
        path = private_file(home_of(db), str(root / name))
        if path.exists() and path.read_text(encoding="utf-8") != content:
            raise PipelineError("Spec artefact was edited; import a new version rather than overwriting it")
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("x", encoding="utf-8", newline="\n") as file:
                file.write(content)
    return str(root)


def save(db, payload, *, reason=None, calculate=False, dry_run=False):
    payload = deepcopy(payload)
    validate(payload, SPEC)
    if calculate:
        payload["quote"]["amount_cents"] = price(payload, configuration(db))
    manager = __import__("contextlib").nullcontext() if dry_run else transaction(db)
    with manager:
        lead = entity(db, "lead", payload["lead_id"])
        if lead["status"] not in {"interested", "spec_drafted", "spec_approved", "quoted"}:
            raise PipelineError("Specification drafting requires an interested lead before client acceptance")
        checked, footer = prepare(db, payload)
        source_thread = thread(db, lead["id"])
        current_thread = thread_hash(db, lead["id"])
        encoded = json.dumps(payload, sort_keys=True)
        previous = db.execute("SELECT s.*,d.payload,d.bindings,d.pricing_hash,d.thread_hash FROM specs s JOIN spec_documents d ON d.spec_id=s.id WHERE s.lead_id=? ORDER BY s.version DESC LIMIT 1", (lead["id"],)).fetchone()
        unchanged = bool(previous and previous["payload"] == encoded and json.loads(previous["bindings"]) == checked["bindings"]
                         and previous["pricing_hash"] == checked["pricing_hash"] and previous["thread_hash"] == current_thread)
        if unchanged:
            result = {"id": previous["id"], "version": previous["version"], "unchanged": True, "status": previous["status"], "blockers": checked["blockers"]}
        else:
            if previous:
                plain(reason, "Human spec revision reason")
            number = db.execute("SELECT COALESCE(MAX(version),0)+1 FROM specs WHERE lead_id=?", (lead["id"],)).fetchone()[0]
            ident = "spec-" + hashlib.sha256(f"{lead['id']}:{number}".encode()).hexdigest()[:24]
            relative = f"leads/{lead['id']}/spec/v{number}"
            documents = render(payload, checked, lead, number, source_thread, footer)
            result = {"id": ident, "version": number, "unchanged": False, "status": "draft", "blockers": checked["blockers"], "path": relative}
            if not dry_run:
                db.execute("INSERT INTO specs(id,lead_id,version,path) VALUES(?,?,?,?)", (ident, lead["id"], number, relative))
                db.execute("INSERT INTO spec_documents(spec_id,payload,bindings,pricing_hash,thread_hash,files,blockers,change_reason) VALUES(?,?,?,?,?,?,?,?)",
                           (ident, encoded, json.dumps(checked["bindings"]), checked["pricing_hash"], current_thread,
                            json.dumps(documents), json.dumps(checked["blockers"]), reason))
                if lead["status"] == "interested":
                    _transition(db, lead["id"], "spec_drafted")
                elif lead["status"] != "spec_drafted":
                    # Explicit revision withdraws the old quote/approval stage;
                    # old versions and their approval/delivery records are retained.
                    db.execute("UPDATE leads SET status='spec_drafted' WHERE id=?", (lead["id"],))
                audit(db, "spec_version_created", ident, {"version": number, "reason": reason, "blockers": checked["blockers"]})
    if not dry_run:
        result["path"] = restore(db, result["id"])
    return {**result, "dry_run": dry_run}


def validate_current(db, spec_id, *, ready=False, current_thread=False):
    row = entity(db, "spec", spec_id)
    if latest_spec(db, row["lead_id"])["id"] != spec_id:
        raise PipelineError("Only the latest specification version can be used")
    metadata = db.execute("SELECT * FROM spec_documents WHERE spec_id=?", (spec_id,)).fetchone()
    if not metadata:
        raise PipelineError("Specification lacks a managed scope/quote contract")
    payload = json.loads(metadata["payload"])
    checked, footer = prepare(db, payload)
    if json.loads(metadata["bindings"]) != checked["bindings"] or metadata["pricing_hash"] != checked["pricing_hash"]:
        raise PipelineError("Spec evidence, identity, or pricing changed; create and review a new version")
    if current_thread and metadata["thread_hash"] != thread_hash(db, row["lead_id"]):
        raise PipelineError("Client thread changed; review a fresh specification version before quoting")
    if ready and checked["blockers"]:
        raise PipelineError("Spec is not ready for G4: " + "; ".join(checked["blockers"]))
    # Hash approval separately, but always verify canonical document integrity
    # before any approval/export/acceptance/build action.
    root = private_file(home_of(db), row["path"])
    expected = json.loads(metadata["files"])
    actual = {str(path.relative_to(root)).replace("\\", "/") for path in root.rglob("*") if path.is_file()} if root.is_dir() else set()
    if actual != set(expected):
        raise PipelineError("Spec document set is missing files or contains unexpected files; restore/review it")
    for name, value in expected.items():
        path = private_file(home_of(db), str(root / name))
        if path.read_text(encoding="utf-8") != value:
            raise PipelineError("Spec artefact changed; create and review a new version")
    return row, payload, checked


def review(db, *, lead_id=None, spec_id=None, limit=20):
    if not 1 <= limit <= 100:
        raise PipelineError("Spec review limit must be 1–100")
    where, params = ("WHERE s.id=?", [spec_id]) if spec_id else (("WHERE s.lead_id=?", [lead_id]) if lead_id else ("", []))
    rows = db.execute("SELECT s.*,d.payload,d.blockers,d.change_reason FROM specs s JOIN spec_documents d ON d.spec_id=s.id " + where + " ORDER BY s.rowid DESC LIMIT ?", [*params, limit]).fetchall()
    output = []
    for row in rows:
        try:
            _, _, checked = validate_current(db, row["id"], current_thread=entity(db, "lead", row["lead_id"])["status"] in {"spec_drafted", "spec_approved"})
            errors = []
        except PipelineError as exc:
            checked, errors = {"blockers": json.loads(row["blockers"])}, [str(exc)]
        output.append({**{k: row[k] for k in row.keys() if k not in {"payload", "blockers"}}, "payload": json.loads(row["payload"]),
                       "blockers": checked["blockers"], "validation_errors": errors,
                       "g4_approved": not errors and approved(db, "G4", "spec", row["id"])})
    return {"specs": output}
