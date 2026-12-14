from contextlib import closing, contextmanager
import sqlite3
from pathlib import Path

from core.orchestrator.config import PipelineError


SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_migrations(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS leads(
 id TEXT PRIMARY KEY, company TEXT NOT NULL, domain TEXT NOT NULL UNIQUE,
 country TEXT, size_estimate INTEGER, contact_email TEXT, contact_source_url TEXT,
 status TEXT NOT NULL DEFAULT 'new', score INTEGER CHECK(score BETWEEN 0 AND 100),
 revision INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS evidence(
 id TEXT PRIMARY KEY, lead_id TEXT NOT NULL REFERENCES leads(id), claim TEXT NOT NULL,
 source_url TEXT NOT NULL, quote TEXT NOT NULL, captured_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS matches(
 id TEXT PRIMARY KEY, lead_id TEXT NOT NULL REFERENCES leads(id), offer_id TEXT NOT NULL,
 problem_summary TEXT NOT NULL, confidence REAL CHECK(confidence BETWEEN 0 AND 1), reasoning TEXT);
CREATE TABLE IF NOT EXISTS emails(
 id TEXT PRIMARY KEY, lead_id TEXT NOT NULL REFERENCES leads(id), kind TEXT NOT NULL CHECK(kind IN ('initial','followup','reply')),
 sequence INTEGER NOT NULL DEFAULT 0, subject TEXT NOT NULL, body TEXT NOT NULL,
 status TEXT NOT NULL DEFAULT 'draft' CHECK(status IN ('draft','approved','sent','rejected')),
 revision INTEGER NOT NULL DEFAULT 1, scheduled_at TEXT, sent_at TEXT,
 UNIQUE(lead_id,kind,sequence));
CREATE TABLE IF NOT EXISTS replies(
 id TEXT PRIMARY KEY, lead_id TEXT NOT NULL REFERENCES leads(id), message_id TEXT UNIQUE,
 raw_body TEXT NOT NULL, received_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, classification TEXT, summary TEXT);
CREATE TABLE IF NOT EXISTS specs(
 id TEXT PRIMARY KEY, lead_id TEXT NOT NULL REFERENCES leads(id), version INTEGER NOT NULL,
 path TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'draft', revision INTEGER NOT NULL DEFAULT 1,
 UNIQUE(lead_id,version));
CREATE TABLE IF NOT EXISTS builds(
 id TEXT PRIMARY KEY, lead_id TEXT NOT NULL REFERENCES leads(id), spec_id TEXT NOT NULL REFERENCES specs(id),
 repo_path TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending', attempts INTEGER NOT NULL DEFAULT 0,
 revision INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS qa_reports(
 id TEXT PRIMARY KEY, build_id TEXT NOT NULL REFERENCES builds(id), round INTEGER NOT NULL CHECK(round BETWEEN 1 AND 3),
 passed INTEGER NOT NULL CHECK(passed IN (0,1)), report_path TEXT NOT NULL, UNIQUE(build_id,round));
CREATE TABLE IF NOT EXISTS suppression(
 email_or_domain TEXT PRIMARY KEY COLLATE NOCASE, reason TEXT NOT NULL, added_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS approvals(
 id INTEGER PRIMARY KEY, gate TEXT NOT NULL CHECK(gate IN ('G1','G2','G3','G4','G5')),
 entity_type TEXT NOT NULL, entity_id TEXT NOT NULL, revision INTEGER NOT NULL,
 fingerprint TEXT NOT NULL, decision TEXT NOT NULL CHECK(decision IN ('approved','rejected')),
 note TEXT NOT NULL, decided_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS agent_runs(
 id TEXT PRIMARY KEY, agent TEXT NOT NULL, project TEXT NOT NULL, runner TEXT NOT NULL,
 model TEXT NOT NULL, input_ref TEXT, output_ref TEXT, outcome TEXT NOT NULL DEFAULT 'reserved',
 started_at TEXT NOT NULL, finished_at TEXT, notes TEXT);
CREATE TABLE IF NOT EXISTS token_ledger(
 run_id TEXT PRIMARY KEY REFERENCES agent_runs(id), input_tokens INTEGER, output_tokens INTEGER,
 reserved_tokens INTEGER NOT NULL, charged_tokens INTEGER NOT NULL, cost REAL,
 estimated INTEGER NOT NULL DEFAULT 1, settled INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS agent_versions(
 agent TEXT NOT NULL, version TEXT NOT NULL, approved_record TEXT NOT NULL, PRIMARY KEY(agent,version));
CREATE TABLE IF NOT EXISTS improvement_proposals(
 id TEXT PRIMARY KEY, agent TEXT NOT NULL, branch TEXT, hypothesis TEXT NOT NULL,
 status TEXT NOT NULL DEFAULT 'proposed', eval_report_path TEXT);
CREATE TABLE IF NOT EXISTS audit_events(
 id INTEGER PRIMARY KEY, action TEXT NOT NULL, entity_id TEXT NOT NULL,
 details TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit_events BEGIN SELECT RAISE(ABORT,'Audit records are append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit_events BEGIN SELECT RAISE(ABORT,'Audit records are append-only'); END;
CREATE TRIGGER IF NOT EXISTS suppression_no_delete BEFORE DELETE ON suppression BEGIN SELECT RAISE(ABORT,'Suppression is permanent'); END;
CREATE TRIGGER IF NOT EXISTS suppression_no_update BEFORE UPDATE ON suppression BEGIN SELECT RAISE(ABORT,'Suppression is permanent'); END;
CREATE TRIGGER IF NOT EXISTS approvals_no_delete BEFORE DELETE ON approvals BEGIN SELECT RAISE(ABORT,'Approvals are append-only'); END;
CREATE TRIGGER IF NOT EXISTS approvals_no_update BEFORE UPDATE ON approvals BEGIN SELECT RAISE(ABORT,'Approvals are append-only'); END;
"""

RESEARCH_SCHEMA = """
CREATE TABLE IF NOT EXISTS research_sources(
 id TEXT PRIMARY KEY, lead_id TEXT NOT NULL REFERENCES leads(id), url TEXT NOT NULL,
 text TEXT NOT NULL, content_hash TEXT NOT NULL, captured_at TEXT NOT NULL,
 provenance TEXT NOT NULL CHECK(provenance IN ('public_fetch','operator_snapshot')),
 UNIQUE(lead_id,url,content_hash));
CREATE TABLE IF NOT EXISTS lead_research(
 lead_id TEXT PRIMARY KEY REFERENCES leads(id), input_hash TEXT NOT NULL,
 assessment TEXT NOT NULL, decision TEXT NOT NULL, reasons TEXT NOT NULL,
 brief TEXT NOT NULL, evaluated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS scout_intake(
 lead_id TEXT PRIMARY KEY REFERENCES leads(id), intake_day TEXT NOT NULL,
 signal TEXT NOT NULL, source_url TEXT, quote TEXT);
"""

OUTREACH_SCHEMA = """
CREATE TABLE IF NOT EXISTS email_drafts(
 email_id TEXT PRIMARY KEY REFERENCES emails(id), payload TEXT NOT NULL, claim_map TEXT NOT NULL,
 offer_id TEXT NOT NULL, g1_fingerprint TEXT NOT NULL, settings_hash TEXT NOT NULL,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS email_edits(
 id INTEGER PRIMARY KEY, email_id TEXT NOT NULL REFERENCES emails(id), revision INTEGER NOT NULL,
 before_payload TEXT NOT NULL, after_payload TEXT NOT NULL, reason TEXT NOT NULL,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS export_batches(
 id TEXT PRIMARY KEY, path TEXT NOT NULL UNIQUE, content_hash TEXT NOT NULL,
 created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS export_items(
 email_id TEXT NOT NULL REFERENCES emails(id), revision INTEGER NOT NULL,
 batch_id TEXT NOT NULL REFERENCES export_batches(id), fingerprint TEXT NOT NULL,
 reserved_day TEXT NOT NULL, status TEXT NOT NULL CHECK(status IN ('pending','confirmed','revoked')),
 PRIMARY KEY(batch_id,email_id,revision));
CREATE UNIQUE INDEX IF NOT EXISTS one_pending_export ON export_items(email_id,revision) WHERE status='pending';
CREATE TRIGGER IF NOT EXISTS edits_no_delete BEFORE DELETE ON email_edits BEGIN SELECT RAISE(ABORT,'Edit history is append-only'); END;
CREATE TRIGGER IF NOT EXISTS edits_no_update BEFORE UPDATE ON email_edits BEGIN SELECT RAISE(ABORT,'Edit history is append-only'); END;
"""

INBOX_SCHEMA = """
CREATE TABLE IF NOT EXISTS inbox_messages(
 id TEXT PRIMARY KEY, message_key TEXT NOT NULL UNIQUE, content_hash TEXT NOT NULL,
 normalized TEXT NOT NULL, source TEXT NOT NULL, reply_id TEXT UNIQUE REFERENCES replies(id),
 disposition TEXT NOT NULL, reason TEXT NOT NULL, captured_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS reply_drafts(
 reply_id TEXT PRIMARY KEY REFERENCES replies(id), email_id TEXT NOT NULL UNIQUE REFERENCES emails(id));
CREATE TABLE IF NOT EXISTS outbound_receipts(
 email_id TEXT PRIMARY KEY REFERENCES emails(id), message_id TEXT NOT NULL UNIQUE,
 recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS inbox_checkpoints(
 account TEXT PRIMARY KEY, uidvalidity TEXT NOT NULL, last_uid INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS inbox_skipped(
 account TEXT NOT NULL, uidvalidity TEXT NOT NULL, uid INTEGER NOT NULL, reason TEXT NOT NULL,
 PRIMARY KEY(account,uidvalidity,uid));
CREATE TABLE IF NOT EXISTS inbox_seen_sources(
 source_key TEXT PRIMARY KEY, inbox_id TEXT NOT NULL REFERENCES inbox_messages(id));
"""

SOLUTION_SCHEMA = """
CREATE TABLE IF NOT EXISTS spec_documents(
 spec_id TEXT PRIMARY KEY REFERENCES specs(id), payload TEXT NOT NULL,
 bindings TEXT NOT NULL, pricing_hash TEXT NOT NULL, thread_hash TEXT NOT NULL,
 files TEXT NOT NULL, blockers TEXT NOT NULL, change_reason TEXT,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS quote_exports(
 spec_id TEXT PRIMARY KEY REFERENCES specs(id), fingerprint TEXT NOT NULL,
 path TEXT NOT NULL UNIQUE, content_hash TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS quote_confirmations(
 spec_id TEXT PRIMARY KEY REFERENCES specs(id), fingerprint TEXT NOT NULL, note TEXT NOT NULL,
 confirmed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS client_acceptances(
 id INTEGER PRIMARY KEY, spec_id TEXT NOT NULL REFERENCES specs(id), fingerprint TEXT NOT NULL,
 reply_id TEXT NOT NULL REFERENCES replies(id), quote TEXT NOT NULL, note TEXT NOT NULL,
 thread_hash TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TRIGGER IF NOT EXISTS acceptances_no_delete BEFORE DELETE ON client_acceptances BEGIN SELECT RAISE(ABORT,'Client acceptance records are append-only'); END;
CREATE TRIGGER IF NOT EXISTS acceptances_no_update BEFORE UPDATE ON client_acceptances BEGIN SELECT RAISE(ABORT,'Client acceptance records are append-only'); END;
"""

BUILD_SCHEMA = """
CREATE TABLE IF NOT EXISTS build_documents(
 build_id TEXT PRIMARY KEY REFERENCES builds(id), workspace TEXT NOT NULL,
 spec_fingerprint TEXT NOT NULL, acceptance_id INTEGER NOT NULL REFERENCES client_acceptances(id),
 payload TEXT NOT NULL, commit_hash TEXT NOT NULL, tree_hash TEXT NOT NULL,
 builder_runner TEXT NOT NULL, builder_model TEXT NOT NULL, builder_run_id TEXT REFERENCES agent_runs(id));
CREATE TABLE IF NOT EXISTS build_revisions(
 id INTEGER PRIMARY KEY, build_id TEXT NOT NULL REFERENCES builds(id),
 commit_hash TEXT NOT NULL, tree_hash TEXT NOT NULL, payload TEXT NOT NULL, reason TEXT NOT NULL,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS qa_executions(
 report_id TEXT PRIMARY KEY REFERENCES qa_reports(id), commit_hash TEXT NOT NULL,
 tree_hash TEXT NOT NULL, plan TEXT NOT NULL, results TEXT NOT NULL, files TEXT NOT NULL,
 reviewer_run_id TEXT REFERENCES agent_runs(id), created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS qa_jobs(
 build_id TEXT NOT NULL REFERENCES builds(id), round INTEGER NOT NULL CHECK(round BETWEEN 1 AND 3),
 commit_hash TEXT NOT NULL, plan_hash TEXT NOT NULL, status TEXT NOT NULL CHECK(status IN ('started','completed')),
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(build_id,round));
CREATE TABLE IF NOT EXISTS product_trials(
 id INTEGER PRIMARY KEY, build_id TEXT NOT NULL REFERENCES builds(id), tree_hash TEXT NOT NULL,
 qa_id TEXT NOT NULL REFERENCES qa_reports(id), note TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS delivery_exports(
 build_id TEXT PRIMARY KEY REFERENCES builds(id), fingerprint TEXT NOT NULL, path TEXT NOT NULL,
 content_hash TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS delivery_confirmations(
 build_id TEXT PRIMARY KEY REFERENCES builds(id), fingerprint TEXT NOT NULL, note TEXT NOT NULL,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TRIGGER IF NOT EXISTS build_revisions_no_update BEFORE UPDATE ON build_revisions BEGIN SELECT RAISE(ABORT,'Build revisions are append-only'); END;
CREATE TRIGGER IF NOT EXISTS build_revisions_no_delete BEFORE DELETE ON build_revisions BEGIN SELECT RAISE(ABORT,'Build revisions are append-only'); END;
CREATE TRIGGER IF NOT EXISTS qa_execution_no_update BEFORE UPDATE ON qa_executions BEGIN SELECT RAISE(ABORT,'QA execution records are append-only'); END;
CREATE TRIGGER IF NOT EXISTS qa_execution_no_delete BEFORE DELETE ON qa_executions BEGIN SELECT RAISE(ABORT,'QA execution records are append-only'); END;
CREATE TRIGGER IF NOT EXISTS product_trials_no_update BEFORE UPDATE ON product_trials BEGIN SELECT RAISE(ABORT,'Product trials are append-only'); END;
CREATE TRIGGER IF NOT EXISTS product_trials_no_delete BEFORE DELETE ON product_trials BEGIN SELECT RAISE(ABORT,'Product trials are append-only'); END;
"""

EVOLUTION_SCHEMA = """
CREATE TABLE IF NOT EXISTS retrospectives(
 id TEXT PRIMARY KEY, evidence TEXT NOT NULL, payload TEXT NOT NULL, files TEXT NOT NULL,
 audit_cursor INTEGER NOT NULL DEFAULT 0,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS evolution_proposals(
 id TEXT PRIMARY KEY REFERENCES improvement_proposals(id), kind TEXT NOT NULL, root TEXT NOT NULL,
 base_commit TEXT NOT NULL, candidate_commit TEXT, payload TEXT NOT NULL, files TEXT NOT NULL,
 before_files TEXT NOT NULL, check_result TEXT, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS evolution_reviews(
 id INTEGER PRIMARY KEY, proposal_id TEXT NOT NULL REFERENCES evolution_proposals(id),
 fingerprint TEXT NOT NULL, decision TEXT NOT NULL CHECK(decision IN ('approved','rejected')),
 note TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS evolution_versions(
 agent TEXT NOT NULL, version TEXT NOT NULL, snapshot TEXT NOT NULL, registry_entry TEXT NOT NULL,
 proposal_id TEXT, commit_hash TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 PRIMARY KEY(agent,version));
CREATE TABLE IF NOT EXISTS evolution_applications(
 proposal_id TEXT PRIMARY KEY REFERENCES evolution_proposals(id), commit_hash TEXT NOT NULL,
 fingerprint TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TRIGGER IF NOT EXISTS retro_no_update BEFORE UPDATE ON retrospectives BEGIN SELECT RAISE(ABORT,'Retrospectives are append-only'); END;
CREATE TRIGGER IF NOT EXISTS retro_no_delete BEFORE DELETE ON retrospectives BEGIN SELECT RAISE(ABORT,'Retrospectives are append-only'); END;
CREATE TRIGGER IF NOT EXISTS evolution_reviews_no_update BEFORE UPDATE ON evolution_reviews BEGIN SELECT RAISE(ABORT,'Reviews are append-only'); END;
CREATE TRIGGER IF NOT EXISTS evolution_reviews_no_delete BEFORE DELETE ON evolution_reviews BEGIN SELECT RAISE(ABORT,'Reviews are append-only'); END;
CREATE TRIGGER IF NOT EXISTS evolution_versions_no_update BEFORE UPDATE ON evolution_versions BEGIN SELECT RAISE(ABORT,'Versions are append-only'); END;
CREATE TRIGGER IF NOT EXISTS evolution_versions_no_delete BEFORE DELETE ON evolution_versions BEGIN SELECT RAISE(ABORT,'Versions are append-only'); END;
CREATE TRIGGER IF NOT EXISTS evolution_applications_no_update BEFORE UPDATE ON evolution_applications BEGIN SELECT RAISE(ABORT,'Applications are append-only'); END;
CREATE TRIGGER IF NOT EXISTS evolution_applications_no_delete BEFORE DELETE ON evolution_applications BEGIN SELECT RAISE(ABORT,'Applications are append-only'); END;
"""

REPORTING_SCHEMA = """
CREATE TABLE IF NOT EXISTS assist_packets(
 id TEXT PRIMARY KEY, stage TEXT NOT NULL, lead_id TEXT, reply_id TEXT,
 binding TEXT NOT NULL, packet TEXT NOT NULL, result TEXT, input_hash TEXT,
 applied_at TEXT,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS run_context(
 run_id TEXT PRIMARY KEY REFERENCES agent_runs(id), tier TEXT NOT NULL, workflow TEXT,
 agent_version TEXT, context_bytes INTEGER NOT NULL, output_hash TEXT, cost_currency TEXT);
CREATE TABLE IF NOT EXISTS report_snapshots(
 id TEXT PRIMARY KEY, kind TEXT NOT NULL, payload TEXT NOT NULL, files TEXT NOT NULL,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TRIGGER IF NOT EXISTS report_snapshots_no_update BEFORE UPDATE ON report_snapshots BEGIN SELECT RAISE(ABORT,'Report snapshots are append-only'); END;
CREATE TRIGGER IF NOT EXISTS report_snapshots_no_delete BEFORE DELETE ON report_snapshots BEGIN SELECT RAISE(ABORT,'Report snapshots are append-only'); END;
"""

GMAIL_SCHEMA = """
CREATE TABLE IF NOT EXISTS gmail_sends(
 id TEXT PRIMARY KEY, email_id TEXT NOT NULL REFERENCES emails(id), revision INTEGER NOT NULL,
 fingerprint TEXT NOT NULL, account TEXT NOT NULL, payload TEXT NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('prepared','dispatching','uncertain','sent','cancelled')),
 created_at TEXT NOT NULL, started_at TEXT, message_id TEXT, thread_id TEXT,
 sent_at TEXT, proof TEXT, finalized INTEGER NOT NULL DEFAULT 0, reconciliation_error TEXT,
 UNIQUE(account,message_id));
CREATE UNIQUE INDEX IF NOT EXISTS one_gmail_delivery ON gmail_sends(email_id)
 WHERE status IN ('prepared','dispatching','uncertain','sent');
CREATE TRIGGER IF NOT EXISTS gmail_no_delete BEFORE DELETE ON gmail_sends
 BEGIN SELECT RAISE(ABORT,'Gmail send records are retained'); END;
CREATE TRIGGER IF NOT EXISTS gmail_snapshot_immutable BEFORE UPDATE ON gmail_sends
 WHEN NEW.id!=OLD.id OR NEW.email_id!=OLD.email_id OR NEW.revision!=OLD.revision
 OR NEW.fingerprint!=OLD.fingerprint OR NEW.account!=OLD.account OR NEW.payload!=OLD.payload
 OR NEW.created_at!=OLD.created_at OR OLD.status='sent'
 OR (OLD.message_id IS NOT NULL AND NEW.message_id IS NOT OLD.message_id)
 OR (OLD.thread_id IS NOT NULL AND NEW.thread_id IS NOT OLD.thread_id)
 BEGIN SELECT RAISE(ABORT,'Gmail snapshots and sent receipts are immutable'); END;
"""

SCHEMA_VERSION = 9


def connect(path: Path, *, readonly=False):
    if not path.exists():
        raise PipelineError("Database missing; run pipeline init first")
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True) if readonly else sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA busy_timeout=5000")
    return db


def migrate(path: Path):
    with closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA foreign_keys=ON")
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            raise PipelineError("Database is newer than this engine; upgrade the engine")
        db.executescript("BEGIN IMMEDIATE;\n" + SCHEMA + RESEARCH_SCHEMA + OUTREACH_SCHEMA + INBOX_SCHEMA + SOLUTION_SCHEMA + BUILD_SCHEMA + EVOLUTION_SCHEMA + REPORTING_SCHEMA + GMAIL_SCHEMA +
                         "\nINSERT OR IGNORE INTO schema_migrations(version) VALUES(1);"
                         "\nINSERT OR IGNORE INTO schema_migrations(version) VALUES(2);"
                         "\nINSERT OR IGNORE INTO schema_migrations(version) VALUES(3);"
                         "\nINSERT OR IGNORE INTO schema_migrations(version) VALUES(4);"
                         "\nINSERT OR IGNORE INTO schema_migrations(version) VALUES(5);"
                         "\nINSERT OR IGNORE INTO schema_migrations(version) VALUES(6);"
                         "\nINSERT OR IGNORE INTO schema_migrations(version) VALUES(7);"
                         "\nINSERT OR IGNORE INTO schema_migrations(version) VALUES(8);"
                         "\nINSERT OR IGNORE INTO schema_migrations(version) VALUES(9);\nPRAGMA user_version=9;\nCOMMIT;")


@contextmanager
def transaction(db):
    if db.in_transaction:
        raise PipelineError("Nested write transactions are not supported")
    db.execute("BEGIN IMMEDIATE")
    try:
        yield
        db.commit()
    except BaseException:
        db.rollback()
        raise
