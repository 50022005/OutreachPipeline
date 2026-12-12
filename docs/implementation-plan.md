# Pipeline implementation plan — Phase 0

Status: Phases 1–8 implemented and verified for the user's current-chat profile: open the folder in Codex and ask for outreach. This uses existing typed validators and G1–G5, with no second model/API setup. See docs/chat-workflow.md, docs/reporting.md, and docs/phase-8-report.md. Local clone/install proofs passed. Optional autonomous agent and live mailbox acceptance remain separately configured; the original live standalone two-runner/fresh-machine acceptance is still pending, not represented as passed.

## Maintained project references

Read `core/constitution.md` and the generated `AGENTS.md` instructions first, then the applicable workflow guide and agent contract. The original implementation prompts have been retired from the current source tree; they are not needed to operate or extend the implemented engine. Historical versions remain available in Git history.

The constitution, human G1–G5 gates, reviewed permissions, and existing validated contracts remain authoritative. Preserve evidence-backed briefs, claim maps, discovery questions, quote terms, and acceptance-criterion QA reports. Keep operational state in the private state directory and client code in separate work repositories; vendor instructions are generated from neutral sources.

## Stack

Use Python 3.13 for the engine, with a packaged `pipeline` CLI, SQLite through the standard library, Pydantic/JSON Schema for validated contracts, PyYAML for configuration, and pytest for tests. Python is available on this machine and fits subprocess orchestration and deterministic data processing while leaving each generated client project's technology independent of the engine.

## Planned repository layout

```text
OutreachPipeline/
  pyproject.toml
  .gitignore
  .env.example                 # names/placeholders only
  README.md
  AGENTS.md                   # generated sections from neutral sources
  CLAUDE.md                   # @AGENTS.md
  GEMINI.md                   # generated
  .claude/agents/             # generated
  .github/workflows/checks.yml
  core/
    __init__.py
    constitution.md
    orchestrator/             # CLI, state machine, scheduler, migrations
    runners/                  # interface, discovery, vendor/generic adapters
    router/                   # capabilities, tiers, bounded fallback
    ledger/                   # reservations, usage, cost, budget limits
    guards/                   # protected paths and approved permissions
  runners/
    claude_code/NOTES.md
    codex/NOTES.md
    gemini/NOTES.md
    generic_shell/NOTES.md
  agents/<name>/
    AGENT.md
    schema.json
    evals/
    CHANGELOG.md
  registry.yaml
  workflows/stella-outreach/
    workflow.yaml
    offers.yaml
    templates/
  knowledge/
    lessons.md
    playbooks/
    retros/                    # sanitized, approved lessons only
  config/
    models.yaml
    budgets.yaml
    stella.yaml
  adapters/render/
  evals/
  tests/
  scripts/
  docs/implementation-plan.md
```

The neutral agent set is scout, qualifier, outreach_writer, reply_triage, architect, builder, qa, supervisor, retrospective, improver, and forge. Sender and tracker are deterministic services rather than LLM agents.

## Private state and work repositories

- `$PIPELINE_HOME`, default `~/.pipeline/`: SQLite, private configuration overrides, `.env`, logs, transcripts, usage ledger, fetched-page cache, leads, email exports, specs, QA artefacts, raw retrospectives, and runner detection results.
- `$PIPELINE_WORKSPACE`, default `~/work/`: one separate Git repository per client or internal project.
- Resolve both environment variables explicitly; reject private-state or work-repository destinations inside the engine repository. Do not create either external directory until `pipeline init` is explicitly run.
- Committed agency configuration contains safe defaults and placeholders. Actual sender details, client information, credentials, and operational records stay in private state.
- Unknown pricing or token usage remains unknown/estimated and labeled accordingly; never report fabricated exact costs.

## Phase 1 implementation sequence

1. Package the CLI, configuration validation, private-path resolution, and idempotent initialization.
2. Add SQLite migrations for workflow records, approvals, suppression, agent runs, token ledger, versions, and improvement proposals; include scheduling and budget reservations.
3. Implement explicit state transitions and transactional gate checks. Record G1 separately from lead qualification; track G3 reply approval and G5 delivery approval explicitly.
4. Add suppression enforcement, dry-run boundaries, audit records, and budget enforcement at run/project/day/week levels.
5. Define runner contracts, inspect installed CLIs' help, and document verified capabilities. Provide adapters with clear unavailable/unauthenticated results rather than guessed flags.
6. Add capability routing, schema validation, one validation retry, bounded fallback, and independent QA routing where available.
7. Render vendor instructions from neutral sources; implement protected-path and approved-permission checks plus generated-file synchronization checks.
8. Add `init`, `doctor`, and opt-in `doctor --smoke`, with offline tests for foundation invariants.

## Validation and completion criteria

- Reject illegal transitions and skipping any required gate, including delivery approval.
- Suppressed recipients cannot be exported/sent; unapproved or subsequently edited messages cannot be sent using stale approval.
- Re-running initialization/migrations/stages does not duplicate operational records.
- Dry-run creates no external effects, and does not launch paid model work implicitly.
- Reject private state paths inside the engine; redact secrets from logs and isolate agent inputs from `.env`.
- Enforce budgets before dispatch; distinguish measured from estimated usage and bounded retries.
- Reject unauthorized constitution/guard modifications and permission increases. A repository hook or human flag alone is not a security boundary: document that CI/OS enforcement needs a separately controlled human authority and protect credentials from agents.
- Test schema failures, fallback exhaustion, generated-file drift, database integrity, and unavailable runner behavior.
- Keep runner smoke tests opt-in because authenticated runner invocations can spend tokens. Fresh-machine validation through two runners remains pending until two runners are available and configured.

## Detected environment

Read-only checks found Python 3.13.5, Node 22.18.0, Git 2.50.0.windows.1, and `codex.exe` on PATH. Claude and Gemini were not found on PATH. Authentication, CLI flags, model availability, and pricing have not been verified; Phase 1 must inspect actual runner help before adapter implementation.

## Open configuration

These values need confirmation before live operations, but do not block building the foundation:

- Agency email, website, and postal/business address.
- Target markets (proposed defaults: US, UK, Canada, Australia), niche, and offer price ranges.
- Available authenticated runners and concrete models for each tier.
- Per-run, per-project, daily, and weekly token/cost limits; currency and verified pricing source.
- Outreach mailbox/domain and inbox access, only when the outreach/replies phases require them.

Until configured, keep external operations disabled and budget-dependent runner dispatch blocked with actionable errors. Preserve default volume limits of 20 new messages/day, three follow-ups, and four-day spacing; outgoing messages start with manual CSV export.

## Later phase boundaries

2. Lead engine and G1; explicitly requested research on ten real companies.
3. Evidence-backed outreach, G2, manual export, and follow-up scheduling.
4. Inbox ingestion, reply triage, suppression, and G3.
5. Architect, specifications, quotes, and G4.
6. Builder and independent QA in separate work repositories; dummy-project proof before client use; G5.
7. Reviewed improvement proposals, Forge, evals, versioning, and rollback.
8. Funnel/token reporting, supervisor brief, and portability verification.

Stop for human approval after each phase, as specified in both prompts. No emails, client contact, paid runner calls, deployments, or client builds are authorized by completion of this plan.
