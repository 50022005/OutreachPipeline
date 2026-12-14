# OutreachPipeline

A reusable outreach workflow you can run from a Codex chat. Bring your own business, target niche, and offers; the pipeline keeps private memory, validates evidence, and tracks human approvals.

## Get started: clone, open in Codex, say “Do outreach”

You need **Codex, Python 3.11+, and Git** available on your computer. The repository is public and MIT-licensed, so anyone can clone and use it.

1. **Clone the repository** in a terminal:

   ```sh
   git clone https://github.com/50022005/OutreachPipeline.git
   cd OutreachPipeline
   ```

2. **Open the cloned `OutreachPipeline` folder in Codex** as your project/workspace. Start a new chat with that folder selected so Codex loads the repository's `AGENTS.md` instructions.

3. **Send this message:**

   ```text
   Do outreach.
   ```

   You can also give it a target immediately:

   ```text
   Do outreach for small accounting firms in the UK.
   ```

**That is enough to get started.** You do not need to read developer documentation, memorize CLI commands, or manually configure background agents first.

### What happens next

Codex reads the project instructions, checks saved pipeline state, and handles ordinary dependency installation and initialization within your computer's permissions. On a first run, it asks for the business information needed for the next step, usually your target niche. It then researches public business sources, validates evidence, and prepares leads for your review. Sender identity and a business address are needed before drafting/export; pricing is requested when a quote needs it.

The current Codex chat supplies the reasoning. **No additional model API keys, second model process, or standalone-runner budgets are required for this chat workflow.** You still need access to Codex and its normal tools; chat usage is subject to your Codex access and limits. The local engine does not measure hosted-chat tokens or cost.

Your business settings, leads, drafts, reports, and client work stay outside this shared engine repository. Private state defaults to `~/.pipeline`; Codex sets it up explicitly. Never put credentials or client data into this repository.

You review leads and approve outgoing drafts at the applicable gates. A supervisor review checks the selected material and prepares a concise decision for you. **You can approve and send here in chat:** with Gmail connected, say “Approve and send these emails through my Gmail” after reviewing the specific recipients and messages. Codex uses the connected Gmail tools, checks the actual sent result, and records it in private state. No SMTP setup is needed. Without a Gmail connector, manual export remains available. See [Gmail sending and supervisor reviews](docs/gmail-connector.md).

The supervisor prepares checks; it does not replace your final G1–G5 decisions. Nothing sends without the applicable approval and selected-email send instruction. Work continues while the chat is active; it does not run unattended after the conversation stops.

### Continue in another chat

Open the same folder in a new Codex chat and say **“Do outreach”** or **“Continue outreach.”** Using the same private state on the same computer, Codex resumes saved targets and pending work. You do not need the original conversation. Custom `PIPELINE_HOME` settings must stay consistent across chats.

See [the chat workflow guide](docs/chat-workflow.md) for details. The sections below document the engine and optional manual commands; they are not extra onboarding steps.

## Engine overview

The engine includes reports, supervisor briefs, chat-scoped handoffs, and portability checks. Contributors can consult [the implementation plan](docs/implementation-plan.md), the workflow guides, and the agent contracts for the implemented architecture.

Scout intake, public page capture, strict qualification, and G1 lead review are implemented. See `docs/lead-engine.md` for input formats and commands. Model agents remain proposed until a human activates them and configures verified models and budgets.

Email drafting, evidence claim maps, G2 review/edits, private CSV export, manual-send confirmations, and follow-up scheduling are implemented. See `docs/outreach.md`. `pipeline send` exports files only; `pipeline gmail` supplies the guarded handoff to the current chat’s connected Gmail tools. The CLI itself has no SMTP or network sender.

Inbox ingestion, conservative reply triage, bounce/complaint suppression, G3 response review, and opt-in read-only IMAP polling are implemented. See `docs/inbox.md`. `.eml`/Maildir import and the synthetic demo need no mailbox credentials.

## Manual installation and developer checks (optional)

Codex can handle the normal chat setup above. For manual setup or development, use Python 3.11+ and Git. From a checkout:

```powershell
python -m pip install -e ".[dev]"
pipeline --help
python -m pytest
pipeline render --check
pipeline guard
```

`python -m core` is equivalent to `pipeline` and works without installing the entry point when run from this checkout. Wheels also bundle the neutral configuration and instruction sources. Develop and regenerate instructions from an editable checkout.

## Initialize private state

Use directories outside the engine repository. Initialization creates private configuration copies without overwriting later human edits, detects installed runner executables, applies migrations, and runs offline health checks.

```powershell
$env:PIPELINE_HOME = Join-Path $HOME '.pipeline'
pipeline init --dry-run
pipeline init
pipeline doctor
pipeline report tokens
pipeline report funnel
```

The default client workspace is `~/work`, with `~/pipeline-projects` used when `~/work` contains the engine checkout. Alternatively put `--home <path> --workspace <path>` before the command. The home and workspace cannot overlap each other or the engine. Importing the engine and running help never initializes state. All commands accept `--dry-run`; mutations are skipped, and runner dry-runs never invoke a model or reserve tokens.

The database, logs, inputs, transcripts, cache, leads, exports, specs, and QA reports live in `PIPELINE_HOME`. Client code belongs in separate repositories under `PIPELINE_WORKSPACE`. Repository configuration holds safe defaults; actual identity information and credentials belong only in private state. On Windows, restrict the private directory's ACL to the operator account; POSIX creation requests mode 0700. ACL isolation must be configured by the machine owner.

## Gates and state

The Python services validate state transitions and perform approval/suppression/budget checks inside SQLite write transactions. Approval records bind the current content: editing email copy, lead evidence, or specification files invalidates the corresponding approval. Rejection supersedes earlier approval. Suppression, approvals, and audit records are append-only through the engine's database protections.

The low-level human review command records decisions for existing entities:

```text
pipeline review G1 lead <id> --decision approved --note "Reviewed public evidence"
pipeline review G2 email <id> --decision approved --note "Reviewed copy and claims"
pipeline review G3 email <reply-draft-id> --decision approved --note "Reviewed reply"
pipeline review G4 spec <id> --decision approved --note "Reviewed scope and quote"
pipeline review G5 build <id> --decision approved --note "Reviewed QA and tried the product"
pipeline suppress example.com --reason "Do not contact"
```

This is a single-operator CLI; it does not authenticate human identity. Do not grant an untrusted agent arbitrary access to the operator's terminal or private database. Use `review leads`, `review emails`, `review replies`, `review specs`, and `review builds` for workflow review.

## Runners and budgets

`config/models.yaml` intentionally has no invented model names. Private copies under `PIPELINE_HOME/config/` take precedence. Confirm available models, authentication, capabilities, and current local CLI flags before setting `verified_at`. Claude/Gemini adapters require verified argument lists because those executables were not available during setup. See `runners/*/NOTES.md`.

Token budgets must be positive integers at all four levels: run, project, UTC day, and Monday-start UTC week. Dispatch reserves the entire per-invocation ceiling transactionally before launching. Pending calls and unknown usage retain their full reservation; measured usage releases unused tokens. At 80% the run records a warning; at the cap further dispatch stops. A runner exceeding its reservation halts later dispatch for human investigation. Cost remains null when verified pricing is unavailable; reports count unknown-cost runs instead of displaying invented zero costs. Dollar-denominated caps are not enabled in this foundation; token limits are the configured spending boundary.

**A process timeout cannot enforce a token ceiling.** The CLI adapters require a separately enforced per-invocation quota, recorded as `external_quota_enforced` and `quota_tokens`, before execution. This assertion must refer to an actual provider/proxy constraint controlled by the operator, not merely a prompt instruction. Codex's inspected help does not expose a hard total-token flag. Model dispatch is intentionally blocked until this requirement and the private budgets/model settings are satisfied.

Ordinary `doctor` is offline. Paid smoke tests require explicit opt-in:

```text
pipeline doctor --smoke --allow-external
```

The test requests tiny schema-validated results from explicitly configured runners. Configuration, authentication, quotas, and budgets must be ready first. Add `--require-runners 2` for the optional two-runner acceptance profile. Live cross-runner validation remains pending; the chat workflow does not require it.

## Guard checks

```text
git config core.hooksPath .githooks
pipeline guard --staged
pipeline guard --base-ref <trusted-base-sha>
```

The hook rejects protected/implementation/prompt/configuration changes without a human review assertion, checks registry entries against the approved permission baseline, and checks generated files against the **staged** neutral sources. For an initial or human-reviewed commit, the human can set `PIPELINE_HUMAN_APPROVED=1`. Never treat that flag as proof of identity. See `docs/security.md` for required CI and OS boundaries.

## What is implemented

- Packaged CLI, private-path validation, idempotent initialization, SQLite migrations through version 9, offline doctor and reports.
- Workflow state machine, G1–G5 records, content binding, immediate permanent suppression, manual-send confirmation safeguards, 20/day cap, three-follow-up limit, and four-day scheduling helper. These services also protect the optional current-chat Gmail handoff.
- Token reservations/settlement, structured-output validation, one global schema repair, bounded fallback, explicit QA runner/model exclusion, input context bounds, and credential redaction.
- Codex adapter with locally verified flags; configurable verified adapters for Claude, Gemini, and generic CLIs; neutral proposed agent contracts and generated vendor instructions.
- Guard hook, CI template, tests, and documentation.

Phase 2 adds `research`, `scout`, `qualify`, `review leads`, `run stella-outreach`, and deterministic `eval`. The in-memory dry-run exercises the actual intake and qualification services while preserving persistent state. Query-based Scout and model-based Qualifier are wired to approved runners and remain blocked until human activation and configuration.

Phase 3 adds `draft`, `review emails`, `send --export`, `send --confirm-sent`, and `schedule`. Draft bodies are assembled from typed units and an engine-owned identity/address/opt-out footer. Editing copy withdraws G2 and pending exports; reapproval is explicit. CSV reservations and confirmations enforce the configured daily cap, with suppression and due-time checks repeated before export.

Phase 4 adds `replies`, `review replies`, and optional outgoing Message-ID recording at manual confirmation. Read-only IMAP uses private configuration, explicit external opt-in, bounded UID fetching, and checkpoints. G3 replies reuse draft integrity, edit history, CSV export, suppression, and manual confirmation controls. G3-approved responses can use the same exact-body Gmail handoff; see its documented standalone-message threading behavior.

Phase 5 adds `spec` and `review specs`: versioned scope, acceptance criteria, architecture, estimates, questions, quote, and build prompt; G4 review; manual proposal export; and captured explicit client acceptance. Pricing stays unknown until the human supplies rate, offer range, and capacity. See `docs/solution.md` and run `python scripts/demo_solution.py` for an offline synthetic demonstration.

Phase 6 adds `build`, `qa`, and `review builds`: accepted-spec text manifests, separate Git repositories, milestone commits, clean-checkout command evidence, three repair rounds, human product trial, G5, and manual delivery export/confirmation. Executing project checks requires a reviewed plan and explicit `--allow-execution`; this is not an OS sandbox. See `docs/builds.md` and `python scripts/demo_build.py`. The dummy proof stops for actual human G5 review.

Phase 7 adds private `retrospective`, bounded `improve`/`forge` branches and diffs, deterministic regression checks, explicit human review/application receipts, version history, rollback proposals, weekly Forge limits, and approved retirement proposals. The pipeline never merges its own changes or edits the protected permission record. See `docs/evolution.md` and `python scripts/demo_evolution.py`.

Phase 8 adds `assist` scoped current-chat tasks, historical/cohort funnel metrics, grouped token/cost/provenance reports, private daily/weekly supervisor briefs, loop/context/budget hints, and an optional cross-runner smoke preflight. See `docs/reporting.md`, `scripts/demo_chat.py`, and `scripts/check_portability.py`. Chat-discovered leads still require independent public fetching and every business gate remains enforced.

There are 55 deterministic contract cases, reported separately from model/tier quality. Current-chat/manual inputs need no agent activation. Standalone model agents remain proposed and blocked pending separate human activation/model/budget/quota setup; the live two-runner/fresh-machine profile has not been run or fabricated.

## Release status

Version 0.9.0 adds current-chat Gmail sending and supervisor preflight to the previously reviewed engine. See [the release checklist](docs/release-review.md), [contributing](CONTRIBUTING.md), and [security boundaries](SECURITY.md). Licensed under [MIT](LICENSE), copyright 2026 Muhammad Hashim. The project is published publicly at [50022005/OutreachPipeline](https://github.com/50022005/OutreachPipeline). Fresh-machine/live-provider acceptance remains unverified.

## Connected Gmail and supervisor preflight

Say “Do outreach, show me the supervisor checks, and send through Gmail after I approve.” The assistant uses `supervise` for selected G1–G5 review cards and `gmail prepare/begin/reported/complete` for one-use connector sends and independently read SENT receipts. Unknown deliveries block retry and remain visible to a fresh chat. Local tests use synthetic connector evidence; real delivery requires the host's connected Gmail tools and your approved messages. See [the connector guide](docs/gmail-connector.md).
