# Lead engine

Implemented in Phase 2: candidate intake, public source capture, conservative qualification, evidence-backed briefs, and explicit G1 review. Model discovery and final assessment are callable through the existing budgeted runner interface; activation, tools, budgets, and model IDs remain human-controlled and unset.

## Upgrade

Run `pipeline init` against the existing private home to apply current migrations without losing leads or configuration (v2 research, v3 outreach, v4 inbox/replies). `pipeline doctor` reports a migration requirement when an older database is opened. No `.env` or credentials are read by the research stages.

## Capture and scout

```text
pipeline research --url https://example.test/about
pipeline scout --input <private-intake.json> --dry-run
pipeline scout --input <private-intake.json>
pipeline scout --input <private-intake.json> --fetch
```

Use a real official company URL for live capture; `.test` names here are synthetic. Research GET requests honor robots policy, validate public IP addresses and redirects, pin DNS-resolved connections, limit page size to 1 MB and each fetcher to 40 HTTP requests, and cache for 24 hours in private state. Login paths, LinkedIn, credentials, and private network targets are excluded. Sources must be HTML or text. Unavailable/denied/oversized pages remain unverified instead of being fabricated.

The intake JSON has `candidates` and `sources` arrays. See `workflows/stella-outreach/schemas/intake.json` for the complete contract:

```json
{
  "candidates": [{
    "company": "Synthetic Example",
    "website": "https://example.test/",
    "country": "US",
    "size_estimate": 8,
    "signal": {
      "claim": "Manual reporting",
      "source_url": "https://example.test/about",
      "quote": "Our operations team compiles reports manually every week."
    },
    "source_urls": ["https://example.test/contact"]
  }],
  "sources": [{
    "url": "https://example.test/about",
    "text": "Our operations team compiles reports manually every week.",
    "captured_at": "2026-12-10T09:00:00+00:00"
  }]
}
```

This minimal example demonstrates intake only; it deliberately lacks enough proof to qualify. All referenced pages need a supplied snapshot or `--fetch`. Operator snapshots are labeled `operator_snapshot`, never mislabeled as independent network verification. `--fetch` independently retrieves current text and records `public_fetch`. Quotes must match after whitespace normalization. All sources currently must be on the company's official domain or its subdomains; third-party job-board signals are conservatively excluded.

Scout deduplicates by canonical website domain, skips suppressed domains and known out-of-profile candidates, and enforces 50 new candidates per UTC day across invocations. Missing country/size is allowed at intake but prevents qualification until supported. Each source keeps capture time, provenance, and content hash in private SQLite storage. The engine repository contains no operational lead data.

`scout --dry-run` uses supplied snapshots without network requests or writes, even if `--fetch` is also supplied. To exercise live reads and both stages without persistent writes, use the workflow preview below.

## Qualify and review

```text
pipeline qualify --input <private-assessments.json>
pipeline qualify --input <private-assessments.json> --lead-id <id> --dry-run
pipeline review leads
pipeline review leads --lead-id <id>
pipeline review leads --lead-id <id> --decision approved --note "Reviewed evidence and fit"
pipeline review leads --lead-id <id> --decision rejected --note "Problem is not clear enough"
```

Assessment files contain `{"assessments": {"<lead-id-or-domain>": {...}}}`. The full contract is in `workflows/stella-outreach/schemas/assessments.json`. Each assessment supplies:

- A qualified/rejected decision, reasoning, confidence, one offer ID, and one problem summary.
- Exact-quote problem evidence plus country and numeric workforce evidence tied to captured official pages.
- A publicly published business email and its official source URL. The engine checks the full address; it never constructs an email from a name/domain.
- Scope fit, estimated delivery days, disqualifiers, and five subjective score components from 0 to 20: problem clarity, evidence strength, offer fit, likely ability to pay, and delivery ease.

Qualification rejects absent/unbacked evidence, unknown/out-of-profile size or country, an unsupported offer, confidence below 0.6, missing published contact, outside scope, disqualifiers, or delivery beyond the offer's timeline. Passing checks are structural/grounding checks, not a guarantee that a quote semantically proves a problem or that a buyer will pay. A deep final assessment and human G1 review supply that judgment. Workforce evidence requires an actual numeric workforce phrase; unrelated report counts do not establish headcount.

When identity passes the deterministic prefilter but the final assessment is missing, the lead stays `researched` rather than being rejected for missing configuration. It can resume when an assessment arrives. Rejected/qualified/downstream leads are not silently reopened or overwritten on rerun. Changing a terminal decision requires a separately reviewed human action; no automatic reopen command is included.

Accepted leads get evidence and offer-match rows, a 0–100 assessment score, and `PIPELINE_HOME/leads/<id>/brief.md`. Review shows evidence, match, source provenance, reasons, and current G1 status. Listing never approves a lead. A G1 rejection supersedes prior approval; qualification does not undo it. Email drafting still requires a current G1 approval. Edits to source snapshots, evidence, assessment, or lead content invalidate that approval.

Briefs are canonical in SQLite; if an artefact write is interrupted, rerunning qualification restores the missing brief without duplicating lead/evidence/match records.

## Workflow preview and real intake

```text
pipeline run stella-outreach --input <private-intake.json> --assessments <private-assessments.json> --dry-run
pipeline run stella-outreach --input <private-intake.json> --fetch --dry-run
pipeline run stella-outreach --input <private-intake.json> --assessments <private-assessments.json>
pipeline eval
```

The preview copies existing suppression, dedupe state, and daily counts into an in-memory SQLite database. It uses the real stage implementations, makes no model calls, and leaves the private database, artefacts, and cache unchanged. With explicit `--fetch`, it makes public read requests but writes no cache. Without that flag it is fully offline. The real workflow stops at G1; it cannot draft or send emails.

`pipeline eval` runs three normal and two adversarial cases for Scout, Qualifier, Outreach Writer, and Reply Triage, without mailbox/model access. These are deterministic regression results, not scores for an unconfigured LLM. `python -m pytest` covers broader foundation, research, outreach, and inbox behavior.

For a reproducible public-seed plumbing demo, use `python scripts/preview_public_seeds.py --input <private-seeds.json> --report <private-report.md>`. Seeds are an object with a `seeds` array of up to ten `{company, website}` entries. This script performs live public reads, then screens attributed snapshots in memory. It deliberately does not infer headcount, country, buying needs, or final assessments. It preserves no full pages or live pipeline records; real-company reports must stay outside the engine repository.

## Opt-in model stages

```text
pipeline scout --query "operations teams compiling spreadsheet reports" --fetch --allow-external
pipeline qualify --lead-id <id> --run-agent --allow-external
```

These commands are implemented but intentionally blocked while Scout/Qualifier remain proposed. A human must approve activation, capability/tool records, concrete verified model mappings, per-agent budgets, global budgets, and actual externally enforced per-call quotas. Scout requires an approved runner exposing both `web_research` and `structured_output`; Qualifier reads only the selected lead's staged captures and needs `structured_output`. The installed Codex adapter does not claim web research capability. No additional permissions or budgets were granted during implementation.

The model output is always revalidated by deterministic source/contact/offer checks. Query-generated signal quotes must also be independently fetched before intake. No model can grant G1 approval.
