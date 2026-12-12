import hashlib
import imaplib
import json
from pathlib import Path
import re
import ssl

from core.orchestrator.config import PipelineError
from core.orchestrator.database import transaction
from core.orchestrator.workflow import audit
from core.inbox.ingest import ingest
from core.inbox.parsing import MAX_MESSAGE_BYTES


def read_secret(home, key):
    # Trusted transport code only. Secrets never enter agent inputs or transcripts.
    if not re.fullmatch(r"[A-Z][A-Z0-9_]{0,80}", key):
        raise PipelineError("Invalid mailbox password key")
    root = Path(home).resolve()
    path = (root / ".env").resolve()
    if not path.is_relative_to(root) or not path.is_file() or path.stat().st_size > 64000:
        raise PipelineError("Configure the mailbox credential in the private .env")
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        raise PipelineError("Mailbox credential file could not be read") from None
    for line in lines:
        name, separator, value = line.partition("=")
        if separator and name.strip() == key:
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
                value = value[1:-1]
            if value:
                return value
    raise PipelineError("Mailbox password key is not configured in private .env")


def poll(db, paths, config, settings, *, allow_external=False, dry_run=False, factory=None):
    if dry_run:
        return {"dry_run": True, "network_requests": 0, "credentials_read": False}
    if not allow_external:
        raise PipelineError("IMAP polling requires explicit --allow-external")
    if not config.get("enabled") or not config.get("host") or not config.get("username"):
        raise PipelineError("Enable and configure the private inbox.yaml before polling")
    maximum = config.get("max_messages", 50)
    timeout = config.get("timeout_seconds", 15)
    port = config.get("port", 993)
    if (isinstance(maximum, bool) or not isinstance(maximum, int) or not 1 <= maximum <= 50
            or not isinstance(timeout, (int, float)) or not 0 < timeout <= 60
            or isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535):
        raise PipelineError("Invalid inbox limits, timeout, or TLS port")
    account = hashlib.sha256(json.dumps([config["host"], port, config["username"], config.get("mailbox", "INBOX")]).encode()).hexdigest()
    password = read_secret(paths.home, config.get("password_key", "PIPELINE_IMAP_PASSWORD"))
    client = None
    output = []
    try:
        client = (factory or imaplib.IMAP4_SSL)(config["host"], port, ssl_context=ssl.create_default_context(), timeout=timeout)
        if client.login(config["username"], password)[0] != "OK":
            raise PipelineError("IMAP authentication failed")
        if client.select(config.get("mailbox", "INBOX"), readonly=True)[0] != "OK":
            raise PipelineError("IMAP mailbox could not be selected read-only")
        _, values = client.response("UIDVALIDITY")
        validity = values[0].decode("ascii") if values and values[0] else ""
        if not validity.isdigit():
            raise PipelineError("IMAP server did not provide UIDVALIDITY")
        checkpoint = db.execute("SELECT * FROM inbox_checkpoints WHERE account=?", (account,)).fetchone()
        last = checkpoint["last_uid"] if checkpoint and checkpoint["uidvalidity"] == validity else 0
        status, values = client.uid("search", None, "UID", f"{last + 1}:*")
        if status != "OK":
            raise PipelineError("IMAP UID search failed")
        uids = sorted({int(value) for value in (values[0] or b"").split() if value.isdigit() and int(value) > last})[:maximum]
        for uid in uids:
            status, details = client.uid("fetch", str(uid), "(RFC822.SIZE)")
            sizes = re.findall(rb"RFC822\.SIZE\s+(\d+)", b" ".join(d for d in details if isinstance(d, bytes)))
            if status != "OK" or len(sizes) != 1:
                raise PipelineError("IMAP size response invalid; checkpoint left before this message")
            if int(sizes[0]) > MAX_MESSAGE_BYTES:
                with transaction(db):
                    db.execute("INSERT OR IGNORE INTO inbox_skipped(account,uidvalidity,uid,reason) VALUES(?,?,?,'Message exceeds 2 MB')", (account, validity, uid))
                    audit(db, "inbox_oversized", account, {"uid": uid, "uidvalidity": validity})
                output.append({"uid": uid, "disposition": "quarantined", "reason": "Message exceeds 2 MB; inspect mailbox manually"})
            else:
                status, parts = client.uid("fetch", str(uid), "(BODY.PEEK[])")
                literals = [part[1] for part in parts if isinstance(part, tuple) and len(part) == 2 and isinstance(part[1], bytes)]
                if status != "OK" or len(literals) != 1:
                    raise PipelineError("IMAP body response invalid; checkpoint left before this message")
                output.append(ingest(db, literals[0], source=f"imap:{account}:{validity}:{uid}", home=paths.home, settings=settings))
            with transaction(db):
                db.execute("INSERT INTO inbox_checkpoints(account,uidvalidity,last_uid) VALUES(?,?,?) "
                           "ON CONFLICT(account) DO UPDATE SET uidvalidity=excluded.uidvalidity,last_uid=excluded.last_uid", (account, validity, uid))
        return {"read_only": True, "messages": output, "processed": len(output)}
    except (imaplib.IMAP4.error, OSError, UnicodeError):
        # Never include server exceptions, which may echo authentication data.
        raise PipelineError("IMAP connection, authentication, or fetch failed; prior committed messages are safe to retry") from None
    finally:
        password = None
        if client is not None:
            try:
                client.logout()
            except (imaplib.IMAP4.error, OSError):
                pass
