# Specifications, quotes, and G4

Phase 5 turns an interested, G1-approved lead into a versioned specification and proposal. Work stays under `PIPELINE_HOME`; client code belongs in a separate repository in the later Builder phase. Run `python scripts/demo_solution.py` for a fully synthetic demonstration with no network or model calls.

## Configure human pricing

Initialization copies `config/solution.yaml` into private configuration. Existing private homes can create that file from the repository template. Set currency, positive integer-cent hourly rate, delivery hours per calendar day, allowed stack, and each relevant offer's `min_cents`/`max_cents`. These are operator decisions. Defaults leave pricing and capacity unknown; unknowns block G4. Prices in the demo are synthetic fixtures.

The fixed quote is the larger of estimated hours times the configured hourly rate and the offer minimum. An estimate above the offer maximum must be reduced or declined. The engine never silently caps an excessive estimate. Payment terms are 50% upfront and the balance on delivery via Wise; odd cents round the upfront half upward. Change requests use a separately approved estimate at the configured hourly rate. No payment is initiated.

## Draft and review

```text
pipeline spec <lead-id>
pipeline spec <lead-id> --input completed-spec.json --calculate-price --reason "Completed discovery and estimates"
pipeline review specs --lead-id <lead-id>
pipeline review specs --spec-id <spec-id> --decision approved --note "Reviewed evidence, scope, criteria, architecture, estimates and quote"
```

The default draft intentionally contains unresolved questions, architecture, estimates, and price. Edit its `payload.json` into a separate input file, preserving the strict contract in `workflows/stella-outreach/schemas/spec.json`. Import changes through the CLI; do not edit generated artifacts in place. Replacing an existing draft requires a human reason and creates the next immutable version. `review specs --spec-id <id> --edit-file <json> --note "Reason"` also imports a revision. Repeating unchanged input preserves its existing decision and restores missing artifacts, without overwriting altered files. All commands support `--dry-run`.

Each version produces scope.md, acceptance_criteria.md, architecture.md, plan.md, quote.md, client_questions.md, build_prompt.md, client_proposal.md, payload.json, and thread_snapshot.json. The engine renders the build prompt from the validated contract; the Architect cannot supply arbitrary builder instructions. Internal snapshots contain private correspondence and must stay private.

Every problem/scope item needs an exact reference to this lead's public evidence or captured new unquoted client text. Blocking discovery answers must be exact attributed client excerpts. Every scope item needs Given/When/Then criteria and a milestone estimate. Unsupported stack, timeline, capacity, or price requires reduction or decline. Reduction proposals are reviewable but cannot receive G4 as delivery specifications.

G4 binds the latest version, artifact content, current G1/source records, pricing configuration, and sender identity. New correspondence before quote handoff requires a revised review. Changed files or configuration invalidate approval. Human review remains responsible for semantic support, realistic estimates, actual offer fit, sufficient questions, testability, and whether the client understands the terms; structural checks cannot decide these.

## Export and record acceptance

```text
pipeline spec <lead-id> --spec-id <spec-id> --export
pipeline spec <lead-id> --spec-id <spec-id> --confirm-quoted --note "Manually delivered the current approved proposal"
pipeline replies --import client-acceptance.eml
pipeline spec <lead-id> --spec-id <spec-id> --accept --reply-id <reply-id> --quote-excerpt "I accept the quote version 1 for USD 400.00." --note "Checked current explicit client acceptance"
```

The excerpt above is only an example. Use the actual captured client's text. Export creates a private proposal file and never sends it. The separate handoff receipt records what the human has already delivered; export alone does not set `quoted`. Only the client proposal is intended for sharing, after G4. It includes the configured sender/address/opt-out footer.

Acceptance requires the latest captured real reply from the verified public contact, an exact new-text excerpt explicitly accepting the scope/quote, and the current version or exact quote amount. Conditional language, rejection, generic interest, or quoted-thread text cannot establish acceptance. Conservative wording checks may reject legitimate but ambiguous acceptance; obtain an unambiguous confirmation rather than bypass the receipt. Receipts are append-only. A later real client message requires fresh acceptance review before a build; outgoing acknowledgements and automatic notices do not invalidate incoming consent.

Acceptance records `client_accepted`; it starts no build and records no payment. Accepted specs cannot be revised through this phase's drafting command. Changes after acceptance require a separate future change-request workflow. Current configuration or evidence changes can invalidate accepted records and require operator resolution; they cannot silently authorize altered work.

## Optional Architect runner

`pipeline spec <lead-id> --run-agent --allow-external` uses the deep tier only after separate human activation, verified model mappings, enforced per-call quota, authentication, and approved budgets. The Architect remains proposed. Its staged input contains one lead's evidence, thread, matched offer, and human pricing; no `.env` or other lead folders are read. Paid runner acceptance has not been exercised. `pipeline eval` checks synthetic deterministic contracts and does not measure model quality.
