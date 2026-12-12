# Reviewed improvement, Forge, and rollback

Phase 7 collects private evidence, stages neutral-source proposals on isolated Git branches, checks deterministic regressions, and records explicit human review and application. Model agents remain proposed. The pipeline never merges a proposal, approves its own changes, activates an agent, or edits the protected permission record.

## Evidence and retrospectives

```text
pipeline retrospective --limit 20
pipeline retrospective --input attributed-retrospective.json --limit 20 --dry-run
pipeline retrospective --input attributed-retrospective.json --limit 20
```

The preview selects compact database evidence: human draft/reply before/after edits and reasons, specification revisions with prior payloads, gate decisions, QA outcomes, token ledger/run outcomes, and lead states. Long fields are explicitly truncated; the combined staged evidence is bounded. It reads no `.env`, raw mailbox, runner transcript directory, or other lead folders. Actual before/after records remain in their original private tables.

Findings reference captured evidence IDs and distinguish observation from root-cause hypothesis. Proposed changes name measurable metrics; unknown gains, costs, and quality remain unknown. Dated Markdown/JSON reports stay in `PIPELINE_HOME/retros/`; do not copy private evidence into shared knowledge. Repeating unchanged input preserves the same record. Private reports are append-only and changed artifacts cannot be silently overwritten.

Private `config/improvement.yaml` controls eligibility after a number of days or distinct newly delivered/won items. Defaults are seven days or 25 completed items. This is an eligibility hint only: it creates no automation, model call, merge, or approval. Use an explicitly requested scheduler separately if desired.

## Propose a bounded change

```text
pipeline improve --engine <editable-engine-checkout> --input sanitized-proposal.json --dry-run
pipeline improve --engine <editable-engine-checkout> --input sanitized-proposal.json
pipeline improve --proposal-id <id> --check
pipeline improve --proposal-id <id> --decision approved --note "Reviewed full neutral diff, evidence, risk, and sanitization"
```

A clean committed baseline is required. This project's initial implementation currently has no initial commit, so an actual proposal against it requires the human to review and commit that baseline first. The implementation and demo never stage or commit the live engine on the human's behalf. Installed wheels need `--engine` pointing to an editable checkout.

The Improver contract is `agents/improver/schema.json`: one registered target agent, hypothesis, expected metric, risk, token-impact estimate or null with a reason, complete replacement text per allowed path, and decision reasons. Accepted paths are the target's AGENT.md, JSON/Markdown evals, sanitized knowledge Markdown, workflow template Markdown/text/JSON, and config/models.yaml tier mappings. Existing golden cases and expected results are immutable; append regression cases instead. Shared lessons are append-only. Executable eval code, deletions, schema/guard/constitution changes, runtime implementation, tools, budgets, authentication, and quota changes are refused. Changed model mappings must invalidate verification and preserve runner settings.

Contact/source/secret patterns and direct gate-weakening requests are refused. These heuristics do not prove sanitization, semantic grounding, or safe intent; human review remains responsible for identifying private names and subtle misleading instructions. Raw retrospective evidence stays private. No automatic lesson merge is enabled.

The engine creates a local clone and `codex/improve/<id>` branch under private proposal state, leaving the active checkout untouched. It writes a PR-style patch and review/check artifacts. Trusted installed engine code evaluates baseline/candidate fixtures in separate processes; candidate Python is never imported or executed. Existing case identities must remain present and passing. These are deterministic contract checks, not live model quality scores. Token impact is declared as an estimate/unknown; cost is unknown without measured usage and verified pricing. No paid model evaluation runs implicitly.

`--check` verifies branch/artifact integrity and reruns the deterministic suite against the unchanged base and candidate. Changed branches, artifacts, golden expectations, or removed coverage cannot reuse review. Failed/interrupted proposals retain private reservation records for human reconciliation and cannot be approved. Repeating the same checked proposal does not create another branch. All creation commands support dry-run without branches, writes, or models.

## Human application and versions

Proposal approval records a human decision; it does not merge or modify source. Registry version/changelog changes and generated instructions are deterministic bookkeeping inside the candidate branch. The existing guard correctly refuses those version/registration differences until its independently reviewed permission record agrees. The pipeline never bypasses or changes that guard.

After reviewing and approving the concrete diff, the human applies the candidate commit manually in the engine checkout and independently updates `core/guards/approved-agents.json` for the reviewed version/registration. Protect this human authority through OS/CI controls. This manual protected-record step follows the constitution; no engine command writes it. Preserve the candidate exactly, commit the human-reviewed result, then record:

```text
pipeline improve --proposal-id <id> --record-applied --note "Manually applied reviewed candidate and separately reviewed permission record"
```

The receipt requires the latest explicit matching approval, a clean committed descendant of the recorded base, matching candidate source, no unrelated changes, passing actual guard/render checks, and the separately synchronized permission record. It records immutable before/after agent snapshots and version receipts without editing the engine. Later rejection supersedes approval. These CLI notes are single-operator attestations, not authentication of human identity.

```text
pipeline rollback <agent> <recorded-version> --engine <editable-engine-checkout>
```

Rollback creates another reviewed branch restoring that recorded agent prompt. It bumps the current patch version and retains accumulated regression cases, knowledge, and current permission constraints. It does not delete history, silently downgrade versions, restore unrelated shared files/model configuration, or merge automatically. It needs the same checks, human approval, separate permission-record synchronization, and manual application. Unrecorded versions cannot be rollback targets.

## Forge and retirement

```text
pipeline forge --engine <editable-engine-checkout> --input sanitized-gap-contract.json
pipeline forge --proposal-id <id> --check
pipeline forge --proposal-id <id> --decision approved --note "Reviewed gap, contract, cases, and proposed-only registration"
pipeline forge --proposal-id <id> --record-applied --note "Manually applied reviewed proposed-only registration and permission record"
pipeline forge --engine <editable-engine-checkout> --retire <agent>
```

Forge requires a gap report (task, frequency, current handling, why current roles do not fit), role, staged inputs, a strict object schema, and at least three normal-valid and two adversarial-invalid named cases. The engine runs these schema cases and adds them to the candidate contract suite. Reference resolution and unreviewed regex schemas are refused, preventing schema validation from becoming an implicit network/execution capability. Nested/bulk inputs are bounded. Schema cases do not establish usefulness or model reliability.

New entries are fixed to proposed, fast tier, no tools, and no budget. Forge cannot replace existing agents, activate them, grant network/email capabilities, or bypass the human permission record. At most two proposal reservations are allowed per UTC week, including rejected/failed/interrupted attempts; identical retries reuse the original proposal.

Retirement is another human-reviewed versioned proposal, keeping files/history and setting status retired only in the candidate. It requires recorded registration age and at least 60 unused days since registration/latest model invocation. Unknown age or recent use blocks it. Active dispatch is already forbidden for retired/proposed agents by the unchanged router.

## Optional models and proof

The retrospective/improver/forge wrappers use the deep tier, explicit `--run-agent --allow-external`, verified models/authentication, enforced per-call quotas, human activation, and approved budgets. Improver/Forge require a compact explicitly selected `--task` JSON. Only staged task data are passed; no whole private lead folders or credentials. No live model invocation has been verified.

`python scripts/demo_evolution.py` makes a disposable neutral fixture with a committed baseline, real isolated improvement/Forge branches, review patches, and regression results. The actual engine remains untouched and both proposals stop for human review. Tests separately simulate human review/application, immutable versions, rollback and retirement, weekly limits, and adversarial attempts against protected paths and gates.

Phase 8 reporting, supervisor brief, and cross-runner portability acceptance remain outside this phase.
