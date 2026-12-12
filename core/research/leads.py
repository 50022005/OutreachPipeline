from datetime import datetime, timedelta, timezone
import hashlib
import json
import re

from core.orchestrator.config import PipelineError, private_file
from core.orchestrator.database import transaction
from core.orchestrator.workflow import (_transition, approved, audit, entity, is_suppressed,
                                        record_approval)
from core.research.contracts import ASSESSMENT, INTAKE, validate
from core.research.pages import clean, domain, official, public_url


COUNTRIES = {"US": ("United States", "USA", "U.S.A."), "UK": ("United Kingdom", "UK", "Great Britain"),
             "CA": ("Canada",), "AU": ("Australia",)}
GENERIC_CONTACTS = {"hello", "hi", "info", "contact", "support", "sales", "team", "office", "business", "help", "enquiries", "inquiries"}


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def utc_stamp(value):
    try:
        timestamp = datetime.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise PipelineError("Source capture time must be an ISO timestamp") from exc
    if timestamp.tzinfo is None or timestamp > datetime.now(timezone.utc) + timedelta(minutes=5):
        raise PipelineError("Source capture time must include timezone and cannot be in the future")
    return timestamp.astimezone(timezone.utc).isoformat()


def quote_present(reference, sources):
    if not reference:
        return False
    source = sources.get(public_url(reference["source_url"]))
    return bool(source and clean(reference["quote"]) in clean(source["text"]))


def _suppressed_domain(db, company_domain):
    return bool(db.execute("SELECT 1 FROM suppression WHERE email_or_domain=?", (company_domain,)).fetchone())


def scout(db, bundle, settings, *, dry_run=False, fetcher=None, now=None):
    validate(bundle, INTAKE)
    now = now or datetime.now(timezone.utc)
    day = now.astimezone(timezone.utc).date().isoformat()
    sources = {}
    for source in bundle["sources"]:
        url = public_url(source["url"])
        if url in sources:
            raise PipelineError("Duplicate source URL in intake; supply one snapshot per URL")
        sources[url] = {**source, "url": url, "captured_at": utc_stamp(source["captured_at"]), "provenance": "operator_snapshot"}
    results = []
    seen = set()
    # A single transaction makes dedupe and the global daily cap atomic.
    context = transaction(db) if not dry_run else __import__("contextlib").nullcontext()
    with context:
        count = db.execute("SELECT COUNT(*) FROM scout_intake WHERE intake_day=?", (day,)).fetchone()[0]
        for candidate in bundle["candidates"]:
            website = public_url(candidate["website"])
            host = domain(website)
            ident = "lead-" + digest(host)[:20]
            base = {"id": ident, "company": candidate["company"], "website": website}
            existing = db.execute("SELECT id,status FROM leads WHERE domain=?", (host,)).fetchone()
            if host in seen or existing:
                results.append({**base, "id": existing["id"] if existing else ident, "result": "duplicate"})
                continue
            seen.add(host)
            if _suppressed_domain(db, host):
                results.append({**base, "result": "suppressed"})
                continue
            if candidate.get("country") and candidate["country"] not in settings["target_countries"]:
                results.append({**base, "result": "outside_target_country"})
                continue
            size = candidate.get("size_estimate")
            if size is not None and not settings["company_size"]["min"] <= size <= settings["company_size"]["max"]:
                results.append({**base, "result": "outside_target_size"})
                continue
            if count >= 50:
                results.append({**base, "result": "daily_cap"})
                continue
            urls = {public_url(candidate["signal"]["source_url"]), *(public_url(u) for u in candidate.get("source_urls", []))}
            captured = {}
            errors = []
            for url in sorted(urls):
                if not official(url, website):
                    errors.append("Source is outside the company's official domain")
                    continue
                try:
                    if fetcher:
                        source = fetcher.fetch(url, write_cache=not dry_run)
                        if not official(source["final_url"], website):
                            raise PipelineError("Source redirected outside the official company domain")
                        captured[url] = source
                    elif url in sources:
                        captured[url] = sources[url]
                    else:
                        errors.append("Source snapshot missing; supply a capture or use --fetch")
                except PipelineError as exc:
                    errors.append(str(exc))
            if not quote_present(candidate["signal"], captured):
                results.append({**base, "result": "unverified_signal", "reasons": errors or ["Signal quote is absent from the source snapshot"]})
                continue
            count += 1
            results.append({**base, "result": "new", "source_count": len(captured), "warnings": errors,
                            "provenance": sorted({s["provenance"] for s in captured.values()})})
            if dry_run:
                continue
            db.execute("INSERT INTO leads(id,company,domain,country,size_estimate) VALUES(?,?,?,?,?)",
                       (ident, candidate["company"], host, candidate.get("country"), size))
            signal = candidate["signal"]
            db.execute("INSERT INTO scout_intake(lead_id,intake_day,signal,source_url,quote) VALUES(?,?,?,?,?)",
                       (ident, day, signal["claim"], public_url(signal["source_url"]), signal["quote"]))
            for url, source in captured.items():
                text = clean(source["text"])
                db.execute("INSERT INTO research_sources(id,lead_id,url,text,content_hash,captured_at,provenance) VALUES(?,?,?,?,?,?,?)",
                           (digest([ident, url, text]), ident, url, text, hashlib.sha256(text.encode()).hexdigest(),
                            source["captured_at"], source["provenance"]))
            audit(db, "scout_intake", ident, {"source_count": len(captured), "warnings": errors})
    return {"dry_run": dry_run, "results": results}


def source_map(db, ident):
    rows = db.execute("SELECT * FROM research_sources WHERE lead_id=? ORDER BY captured_at,id", (ident,)).fetchall()
    return {r["url"]: dict(r) for r in rows}


def check_assessment(lead, sources, assessment, settings, offers):
    reasons = []
    if not lead["country"] or lead["country"] not in settings["target_countries"]:
        reasons.append("Target country is missing or outside configured markets")
    if lead["size_estimate"] is None or not settings["company_size"]["min"] <= lead["size_estimate"] <= settings["company_size"]["max"]:
        reasons.append("Company size is unknown or outside the configured range")
    if assessment is None:
        return reasons + ["No structured final qualification assessment supplied"]
    validate(assessment, ASSESSMENT)
    if assessment["decision"] == "rejected":
        reasons.append("Assessor rejected: " + assessment["reasoning"])
    if assessment["confidence"] < .6:
        reasons.append("Assessment confidence is below 0.6")
    if not assessment["scope_fit"] or assessment["disqualifiers"]:
        reasons.append("Assessment is outside scope or has disqualifiers")
    offer = next((o for o in offers["offers"] if o["id"] == assessment["offer_id"]), None)
    if offer is None:
        reasons.append("No valid offer-menu match")
    else:
        numbers = [int(n) for n in re.findall(r"\d+", offer["timeline"])]
        maximum = max(numbers) * (7 if "week" in offer["timeline"] else 1)
        if assessment["estimated_days"] is None or assessment["estimated_days"] > maximum:
            reasons.append("Estimated delivery exceeds the offer timeline or is unknown")
    evidence = assessment["evidence"]
    if not evidence:
        reasons.append("No problem evidence supplied")
    for item in evidence:
        if not official(item["source_url"], "https://" + lead["domain"]) or not quote_present(item, sources):
            reasons.append("A problem claim lacks an exact quote from an official captured source")
    country_proof = assessment["country_evidence"]
    if not quote_present(country_proof, sources) or not any(re.search(r"(?<!\w)" + re.escape(alias) + r"(?!\w)", country_proof["quote"], re.I)
                                                           for alias in COUNTRIES.get(lead["country"], ())):
        reasons.append("Country is not supported by a captured official quote")
    size_proof = assessment["size_evidence"]
    number = str(lead["size_estimate"])
    workforce_pattern = (r"\b(?:team|staff|workforce)(?:\s+(?:of|has|includes|consists of))?\s+" + number + r"\b|\b" +
                         number + r"\s+(?:(?:full|part)[ -]time\s+)?(?:employees|people|staff|team members)\b")
    if (not quote_present(size_proof, sources) or lead["size_estimate"] is None
            or not re.search(workforce_pattern, size_proof["quote"], re.I)):
        reasons.append("Size is not supported by a numeric workforce quote")
    email, contact_url = assessment["contact_email"], assessment["contact_source_url"]
    if not email or not contact_url or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
        reasons.append("No published business contact email supplied")
    else:
        source = sources.get(public_url(contact_url))
        published = set(re.findall(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?",
                                   source["text"].casefold())) if source else set()
        if (not official(contact_url, "https://" + lead["domain"]) or email.casefold() not in published):
            reasons.append("Contact email is absent from a captured official company page")
        # The intake never guesses an address; publication is always required.
    if any(s["content_hash"] != hashlib.sha256(s["text"].encode()).hexdigest() for s in sources.values()):
        reasons.append("Captured source content hash does not match")
    return list(dict.fromkeys(reasons))


def _brief(lead, assessment, decision, reasons, sources):
    lines = [f"# {lead['company']}", "", f"Decision: {decision}; human approval required before outreach.",
             f"Website: https://{lead['domain']}", f"Country: {lead['country'] or 'unknown'}; size estimate: {lead['size_estimate'] or 'unknown'}", ""]
    if assessment and decision == "qualified":
        lines += ["## Assessment (judgment, subject to human review)", assessment["problem_summary"],
                  f"Offer: {assessment['offer_id']}; confidence: {assessment['confidence']}", assessment["reasoning"], ""]
        for item in assessment["evidence"]:
            lines += [f"- {item['claim']} — {item['source_url']}", f"  Quote: {item['quote']}"]
    lines += ["", "## Reasons"] + ["- " + r for r in reasons or ["All deterministic qualification checks passed; awaiting G1"]]
    lines += ["", "## Source provenance"] + [f"- {url}: {s['provenance']}; captured {s['captured_at']}" for url, s in sorted(sources.items())]
    return "\n".join(lines) + "\n"


def qualify(db, assessments, settings, offers, *, home=None, lead_id=None, dry_run=False):
    # Validate all supplied assessments before making any changes.
    for value in assessments.values():
        validate(value, ASSESSMENT)
    rows = db.execute("SELECT * FROM leads" + (" WHERE id=?" if lead_id else "") + " ORDER BY id", (lead_id,) if lead_id else ()).fetchall()
    if lead_id and not rows:
        raise PipelineError("Unknown lead")
    output = []
    for original in rows:
        ident = original["id"]
        sources = source_map(db, ident)
        assessment = assessments.get(ident, assessments.get(original["domain"]))
        input_hash = digest([dict(original), sources, assessment, settings, offers])
        previous = db.execute("SELECT * FROM lead_research WHERE lead_id=?", (ident,)).fetchone()
        if original["status"] not in {"new", "researched"}:
            if previous and home and not dry_run:
                path = private_file(home, f"leads/{ident}/brief.md")
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(previous["brief"], encoding="utf-8")
            output.append({"id": ident, "company": original["company"], "decision": original["status"], "unchanged": True,
                           "reasons": json.loads(previous["reasons"]) if previous else ["Lead has already left research"]})
            continue
        reasons = check_assessment(original, sources, assessment, settings, offers)
        if is_suppressed(db, original):
            decision = "suppressed"
            reasons = ["Recipient or company domain is suppressed"]
        else:
            # A missing model/operator assessment is a configuration gap, not a
            # rejection when the deterministic identity prefilter passed.
            pending = assessment is None and reasons == ["No structured final qualification assessment supplied"]
            decision = "researched" if pending else ("rejected" if reasons else "qualified")
            if assessment and assessment["contact_email"]:
                preview = dict(original)
                preview["contact_email"] = assessment["contact_email"]
                if is_suppressed(db, preview):
                    decision, reasons = "suppressed", ["Published contact is suppressed"]
        brief = _brief(original, assessment, decision, reasons, sources)
        score = sum(assessment["score_components"].values()) if assessment and decision == "qualified" else None
        result = {"id": ident, "company": original["company"], "decision": decision, "score": score, "reasons": reasons,
                  "human_approved": False, "provenance": sorted({s["provenance"] for s in sources.values()})}
        if not dry_run:
            with transaction(db):
                # Recheck current status and suppression inside the write lock.
                current = entity(db, "lead", ident)
                if current["status"] not in {"new", "researched"}:
                    raise PipelineError("Lead changed during qualification; rerun")
                suppression_check = dict(current)
                if assessment and assessment["contact_email"]:
                    suppression_check["contact_email"] = assessment["contact_email"]
                if is_suppressed(db, suppression_check):
                    decision, reasons = "suppressed", ["Recipient or company domain is suppressed"]
                    result.update(decision=decision, reasons=reasons, score=None)
                    brief = _brief(current, assessment, decision, reasons, sources)
                if current["status"] == "new" and decision != "suppressed":
                    _transition(db, ident, "researched")
                if decision == "qualified":
                    for index, item in enumerate(assessment["evidence"]):
                        db.execute("INSERT INTO evidence(id,lead_id,claim,source_url,quote) VALUES(?,?,?,?,?)",
                                   (f"{ident}-e{index}", ident, item["claim"], public_url(item["source_url"]), item["quote"]))
                    db.execute("INSERT INTO matches(id,lead_id,offer_id,problem_summary,confidence,reasoning) VALUES(?,?,?,?,?,?)",
                               (ident + "-match", ident, assessment["offer_id"], assessment["problem_summary"], assessment["confidence"], assessment["reasoning"]))
                    db.execute("UPDATE leads SET contact_email=?,contact_source_url=?,score=?,revision=revision+1 WHERE id=?",
                               (assessment["contact_email"].casefold(), public_url(assessment["contact_source_url"]), score, ident))
                if decision == "suppressed":
                    db.execute("UPDATE leads SET status='suppressed' WHERE id=?", (ident,))
                    audit(db, "qualification_suppressed", ident, {"reasons": reasons})
                elif decision != "researched":
                    _transition(db, ident, decision)
                db.execute("INSERT INTO lead_research(lead_id,input_hash,assessment,decision,reasons,brief) VALUES(?,?,?,?,?,?) "
                           "ON CONFLICT(lead_id) DO UPDATE SET input_hash=excluded.input_hash,assessment=excluded.assessment,"
                           "decision=excluded.decision,reasons=excluded.reasons,brief=excluded.brief,evaluated_at=CURRENT_TIMESTAMP",
                           (ident, input_hash, json.dumps(assessment), decision, json.dumps(reasons), brief))
                audit(db, "qualify", ident, {"decision": decision, "reasons": reasons, "input_hash": input_hash})
            if home:
                path = private_file(home, f"leads/{ident}/brief.md")
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(brief, encoding="utf-8")
        output.append(result)
    return {"dry_run": dry_run, "results": output}


def review_leads(db, *, lead_id=None, limit=20):
    if not 1 <= limit <= 100:
        raise PipelineError("Review limit must be between 1 and 100")
    rows = db.execute("SELECT * FROM leads" + (" WHERE id=?" if lead_id else " WHERE status='qualified'") +
                      " ORDER BY score DESC,id LIMIT ?", (lead_id, limit) if lead_id else (limit,)).fetchall()
    output = []
    for lead in rows:
        research = db.execute("SELECT * FROM lead_research WHERE lead_id=?", (lead["id"],)).fetchone()
        output.append({**dict(lead), "g1_approved": approved(db, "G1", "lead", lead["id"]),
                       "evidence": [dict(r) for r in db.execute("SELECT * FROM evidence WHERE lead_id=? ORDER BY id", (lead["id"],))],
                       "matches": [dict(r) for r in db.execute("SELECT * FROM matches WHERE lead_id=?", (lead["id"],))],
                       "sources": [{k: s[k] for k in ("url", "content_hash", "captured_at", "provenance")} for s in source_map(db, lead["id"]).values()],
                       "brief": research["brief"] if research else None,
                       "reasons": json.loads(research["reasons"]) if research else []})
    return {"leads": output}


def decide_lead(db, ident, decision, note):
    record_approval(db, "G1", "lead", ident, decision, note)
    return {"id": ident, "decision": decision, "gate": "G1"}
