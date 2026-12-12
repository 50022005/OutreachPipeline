import hashlib
import json
import zipfile

from core.orchestrator.config import PipelineError, private_file
from core.orchestrator.database import transaction
from core.orchestrator.workflow import _transition, approval_fingerprint, audit, entity, require_approval
from core.outreach.contracts import plain
from core.outreach.drafts import home_of
from core.builds.qa import validate_report
from core.builds.repository import tree
from core.builds.service import validate_build


def trial(db, build_id, note, *, dry_run=False):
    plain(note, "Human product trial note")
    manager = __import__("contextlib").nullcontext() if dry_run else transaction(db)
    with manager:
        row, metadata, _, _ = validate_build(db, build_id)
        report = validate_report(db, build_id)
        if entity(db, "lead", row["lead_id"])["status"] != "qa_passed":
            raise PipelineError("Product trial requires passed QA awaiting G5")
        previous = db.execute("SELECT * FROM product_trials WHERE build_id=? ORDER BY id DESC LIMIT 1", (build_id,)).fetchone()
        if previous and previous["qa_id"] == report["id"] and previous["tree_hash"] == metadata["tree_hash"]:
            return {"build_id": build_id, "unchanged": True, "dry_run": dry_run}
        if not dry_run:
            db.execute("INSERT INTO product_trials(build_id,tree_hash,qa_id,note) VALUES(?,?,?,?)", (build_id, metadata["tree_hash"], report["id"], note))
            audit(db, "human_product_trial_recorded", build_id, {"qa_id": report["id"], "note": note})
    return {"build_id": build_id, "product_tried": not dry_run, "dry_run": dry_run}


def ready(db, build_id):
    row, metadata, _, _ = validate_build(db, build_id)
    report = validate_report(db, build_id)
    tested = db.execute("SELECT * FROM product_trials WHERE build_id=? ORDER BY id DESC LIMIT 1", (build_id,)).fetchone()
    if not tested or tested["tree_hash"] != metadata["tree_hash"] or tested["qa_id"] != report["id"]:
        raise PipelineError("G5 requires a recorded human product trial of this tested code")
    return row


def export(db, build_id, *, dry_run=False):
    manager = __import__("contextlib").nullcontext() if dry_run else transaction(db)
    with manager:
        row = ready(db, build_id)
        if entity(db, "lead", row["lead_id"])["status"] != "qa_passed":
            raise PipelineError("Delivery export requires the passed-QA stage")
        require_approval(db, "G5", "build", build_id)
        _, metadata, root, _ = validate_build(db, build_id)
        fingerprint = approval_fingerprint(db, "build", row)
        path = private_file(home_of(db), f"exports/{build_id}-delivery.zip")
        previous = db.execute("SELECT * FROM delivery_exports WHERE build_id=?", (build_id,)).fetchone()
        if previous:
            if previous["fingerprint"] != fingerprint or not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != previous["content_hash"]:
                raise PipelineError("Delivery export changed; preserve it for operator reconciliation")
        elif not dry_run:
            path.parent.mkdir(parents=True, exist_ok=True)
            # Exclusive create never overwrites a prior unrecorded delivery.
            with path.open("xb") as stream, zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as archive:
                snapshot = tree(root)
                if hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest() != metadata["tree_hash"]:
                    raise PipelineError("Source changed while preparing delivery")
                for name in sorted(snapshot):
                    content = (root / name).read_bytes()
                    if hashlib.sha256(content).hexdigest() != snapshot[name]:
                        raise PipelineError("Source changed while assembling delivery")
                    archive.writestr(name, content)
            checksum = hashlib.sha256(path.read_bytes()).hexdigest()
            db.execute("INSERT INTO delivery_exports(build_id,fingerprint,path,content_hash) VALUES(?,?,?,?)", (build_id, fingerprint, str(path.relative_to(home_of(db))), checksum))
            audit(db, "delivery_exported_for_manual_handoff", build_id, {"path": str(path), "commit": metadata["commit_hash"]})
    return {"build_id": build_id, "path": str(path), "dry_run": dry_run, "delivered": False, "deployed": False}


def confirm(db, build_id, note, *, dry_run=False):
    plain(note, "Human delivery confirmation note")
    manager = __import__("contextlib").nullcontext() if dry_run else transaction(db)
    with manager:
        row = ready(db, build_id)
        require_approval(db, "G5", "build", build_id)
        fingerprint = approval_fingerprint(db, "build", row)
        previous = db.execute("SELECT * FROM delivery_confirmations WHERE build_id=?", (build_id,)).fetchone()
        if previous and previous["fingerprint"] == fingerprint and entity(db, "lead", row["lead_id"])["status"] == "delivered":
            return {"build_id": build_id, "unchanged": True, "dry_run": dry_run}
        exported = db.execute("SELECT * FROM delivery_exports WHERE build_id=?", (build_id,)).fetchone()
        if not exported or exported["fingerprint"] != fingerprint:
            raise PipelineError("Export the current G5-approved code before recording actual delivery")
        path = private_file(home_of(db), exported["path"])
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != exported["content_hash"]:
            raise PipelineError("Delivery archive changed or is missing")
        if not dry_run:
            db.execute("INSERT INTO delivery_confirmations(build_id,fingerprint,note) VALUES(?,?,?)", (build_id, fingerprint, note))
            _transition(db, row["lead_id"], "delivered")
            db.execute("UPDATE builds SET status='delivered' WHERE id=?", (build_id,))
            audit(db, "manual_delivery_confirmed", build_id, {"note": note})
    return {"build_id": build_id, "delivered": not dry_run, "dry_run": dry_run, "deployed": False}
