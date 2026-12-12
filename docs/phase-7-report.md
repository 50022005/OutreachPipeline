# Phase 7 implementation report

Implemented on 2026-12-12 following the user's instruction to continue from the Phase 6 boundary. V2's phase order governs: reviewed improvement and Forge precede Phase 8 reporting/portability.

## Delivered

- Schema v7 adds immutable private retrospectives, isolated proposal records, append-only human review, before/after version snapshots, and human-applied verification receipts. Existing operational gates and audit protections remain unchanged.
- Compact database evidence captures human draft/reply before/after edits and reasons, prior/current specification payloads, gate decisions, QA/run outcomes, token ledger usage/cost labels, and lead states. Findings/hypotheses require captured evidence IDs; long excerpts are labeled truncated. Reports remain dated private state. No credential file or raw lead folder is read.
- Configurable manual eligibility hints for weekly or completed-item cycles, without creating an automation or dispatching models. Defaults are seven days or 25 distinct newly delivered/won items.
- Strict neutral proposals limited to the target prompt, non-executable eval fixtures, sanitized knowledge, workflow templates, and model tier mappings. Existing golden cases/expected results cannot be rewritten; lessons remain append-only. Protected paths, code changes, tools/budgets/authentication/quota changes, explicit gate weakening, and recognizable private/secret additions are refused.
- Separate local clone and codex proposal branches, PR-style patches, commit/artifact binding, deterministic baseline/candidate regression checks, retained case identities, and token-impact estimate/unknown labels. Trusted installed core code evaluates candidate data; candidate Python is never imported. Explicit checks rerun without invoking models or generated commands.
- Human review cannot merge source. Actual application is a separate manual human operation, including independently reviewed version/registration synchronization in the protected permission record. The receipt verifies exact reviewed source, clean committed ancestry, no unrelated changes or unrelated permission approvals, actual guard/render success, and the latest matching human decision. The engine never writes that protected record.
- Immutable original/current agent snapshots and agent_versions receipts. Rollback restores a recorded approved prompt as a new patch-version proposal while retaining accumulated regression cases and permission constraints; it requires the same checks/review/manual application.
- Forge gap/schema contracts require at least three normal-valid and two adversarial-invalid named cases. New candidates are fixed to proposed/fast/no tools/no budget. JSON schema reference retrieval and unreviewed regex execution are refused. Reservations enforce two proposals per UTC week, including rejected/failed/interrupted attempts. Retirement is a reviewed versioned proposal after 60 unused days with known registration age.
- Optional deep-tier Retrospective/Improver/Forge runner integration with explicitly staged compact tasks and existing quota/budget guards. Every role remains proposed; no live model invocation or agent activation occurred.
- Fifteen new deterministic contract cases extend the suite to fifty. docs/evolution.md documents operations and limits; scripts/demo_evolution.py produces real synthetic branches/diffs while leaving human review/application pending.

## Validation

- **289 regression tests passed**, including 32 evolution cases and all 257 earlier checks. They exercised real disposable branches, simulated human application/permission-record synchronization, unrelated-permission refusal, immutable versions, rollback, Forge quotas/retirement, review tampering/rejection, path limits, credential refusal, golden-case preservation, and reference/network/regex refusal.
- **50/50 deterministic contract cases passed**, with zero model calls. New Python undefined-name/unused-import lint, generated-instruction synchronization, and the unchanged permission baseline checks passed.
- Focused private-evidence/credential-input checks passed again after tightening linked-file handling. The full-source credential file was never read by those checks.
- The final v0.7.0 wheel installed in a fresh temporary virtual environment. Outside the checkout it passed all fifty evals, initialized schema v7/private eligibility configuration, loaded bundled contracts/guide/knowledge, completed retrospective dry-run, and produced real isolated improvement/Forge branches with 50/55 passing cases. Source stayed unchanged and no human review/application or model call was fabricated. An initial wheel check caught omitted neutral knowledge; wheel/source-distribution inclusion was fixed, and both corrected artifacts were verified.

The synthetic demo produced a 50-case improvement branch and a 55-case Forge branch (five additional schema cases). Both remain pending human review. Its commits, isolated branches, patches, and deterministic results are real; the actual engine was not committed, merged, approved, or altered by the demonstration. Tests separately label all simulated human approvals/application records.

## Boundaries and remaining setup

The live engine has no initial Git commit and its files remain untracked. A human must review and commit that baseline before using real proposal branches. The implementation refuses to synthesize approval or bypass the installed guard to bootstrap it. The existing guard also intentionally requires separate human version/registration permission-record review; this phase preserves that requirement instead of weakening guard code.

Pattern scans and deterministic schema checks cannot prove semantic safety, sanitization, useful hypotheses, actual model quality, or improved business outcomes. Human review must catch private names, misleading reasoning, subtler malicious instructions, inappropriate tiers, and vanity-metric tradeoffs. Token/cost impact remains estimated or unknown until measured live with verified models/pricing. No automatically merged lesson, live PR push, deployment, payment, client contact, or scheduled model cycle was created.

Automatic active-source application, executable/new-core eval plugins, binary/deletion proposals, full historical shared-file rollback, complex referenced/regex Forge schemas, and agent activation are outside this bounded workflow. Interrupted proposals are preserved for operator reconciliation. Source/permission changes remain human-owned, and the CLI does not authenticate human identity; independent OS/CI authority is still required.

Phase 8 (reporting, supervisor brief, and cross-runner portability acceptance) has not started. Stop at this phase boundary for human approval under AGENTS.md and both master prompts.
