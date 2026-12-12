# Phase 6 implementation report

Implemented on 2026-12-11 following the user's instruction to continue from the Phase 5 boundary.

## Delivered

- Schema v6 records managed build provenance, append-only revision history, committed code hashes, QA round reservations, immutable execution evidence, human product trials, delivery exports, and manual handoff receipts.
- `build` accepts a strict bounded UTF-8 file manifest for the current G4-approved and client-accepted specification. The engine allocates a separate standalone Git repository under the private operator's project workspace, commits by approved milestone, requires README/environment placeholders and tests per criterion, and records extras as change requests. Importing code never executes it.
- Path containment, Windows reserved/control path checks, case-insensitive duplicates, secret-pattern checks, explicit credential-read refusals, repository-content binding, and actual audited runner provenance. The Builder cannot overwrite engine handoffs or supply the independent QA suite. Unrecognized or occupied paths are preserved for human reconciliation rather than overwritten.
- `qa` executes only an independently reviewed typed command plan with explicit execution opt-in and a human note. Independent QA test files are staged outside the Builder repository. Checks run from a fresh committed clone in separate processes, with filtered credentials/profile variables and disabled Git hooks. All nine categories and an independently staged end-to-end check per acceptance criterion are required.
- QA records command argv, real exit status, captured/escaped output, criterion mapping, source/QA-suite integrity, reproduction steps, manual checklist, and stated coverage limitations. Models cannot override failed commands or modified source. Reservations/audit entries precede execution; interrupted or concurrent jobs cannot silently repeat a round.
- Failed reports return to the same accepted scope for reasoned repairs and new milestone commits. A maximum of three rounds is enforced; a third failure records escalation and prevents further Builder calls or repairs. A changed plan cannot relabel the same failed commit as passed.
- G5 requires current passed QA and an actual recorded human product trial. Approval binds the code/commit, specification, incoming client thread, full QA artifacts, and trial. Source ZIP export is separate from actual manual-delivery confirmation. There is no deployment, payment, or message transport.
- Optional Builder and QA model wrappers use isolated staged contexts. QA excludes both the Builder runner and model. All agents remain proposed, without tools or budgets; no live model invocation occurred. Constitution, guard implementation, permission baseline, and outreach volume limits were unchanged.
- Ten new deterministic contract cases, operator instructions in docs/builds.md, and a real local dummy-project proof in scripts/demo_build.py. The proof intentionally stops at qa_passed for actual human G5 review.

## Validation

- 35/35 offline deterministic contract cases passed, without generated code execution or model calls.
- Python undefined-name/unused-import lint passed for all new modules, the demo, and integration tests. Generated instructions and the approved-permission baseline checks passed.
- v0.6.0 built and installed in a fresh temporary environment. Outside the checkout, the CLI initialized schema v6, loaded bundled Builder/QA contracts and the guide, passed all 35 evals, and executed the real independently staged dummy suite successfully. Both source and independent suite remained unchanged; G5 stayed pending.
- Delivery checks passed after adding byte-for-byte verification against the approved tree during ZIP assembly. Modified archives cannot be confirmed as delivered.

- **257 regression tests passed**, including 37 build/QA/delivery cases and all 220 earlier checks. Focused reruns also verified credential filtering/path refusal, approved-byte delivery assembly, and the `codex/build` project branch with milestone commits after the final edits.

The final dummy application uses only the Python standard library and implements exact regional CSV totals. Its independently staged suite runs clean README setup in a fresh venv, Builder unit tests plus independent behavior tests, real CLI integration/e2e checks, empty/malformed/decimal/large/negative/wrong-type cases, formula-like region rejection, dependency inventory audit, syntax/style checks, and annotation/runtime type-contract checks. No static typechecker or runtime vulnerability-advisory score is claimed. Coverage remains explicitly unmeasured as a percentage.

All contacts, correspondence, pricing, G1–G4 decisions, and client-acceptance records in the proof are synthetic. Its project code, Git commits, subprocess executions, and results are real. No human trial, G5 decision, delivery, or client build is fabricated by the demo. Integration tests use separately labeled simulated G5/delivery records to test enforcement.

## Remaining setup and boundaries

The execution environment is not an OS sandbox. Operators must isolate untrusted code through OS/container permissions; a filtered environment, local clone, heuristic secret scan, and timeout cannot prohibit arbitrary filesystem/network access or all child processes. Execution requires explicit opt-in after reviewing the commands and independent test code. No containment guarantee is claimed.

Actual projects need appropriate dependency advisories, static types where applicable, meaningful coverage, security/auth/API failure checks, manual product review, and realistic accepted scope. The dummy's narrow checks are not evidence that arbitrary generated applications are safe or complete. Model execution additionally requires separate activation, authentication, verified mappings, enforced quotas, and approved budgets; cross-model live QA has not been exercised.

Recorded source repositories remain immutable between engine imports; run trial copies or the retained QA checkout. Interrupted jobs and partial filesystem/Git writes require operator reconciliation. SQLite cannot roll back Git/filesystem effects, and no automated reset of failed rounds or accepted specifications is provided. Larger/binary projects and changes after acceptance need separately reviewed extensions.

Phase 7 (reviewed improvement proposals, Forge, eval regression/versioning, and rollback) has not started. Stop at this boundary for human approval as required by AGENTS.md and both master prompts.
