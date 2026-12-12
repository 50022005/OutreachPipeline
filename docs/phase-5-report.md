# Phase 5 implementation report

Implemented on 2026-12-11 following the user's instruction to continue.

## Delivered

- Schema v5 adds canonical specification documents, private proposal exports, manual quote handoff receipts, and append-only client acceptance receipts. Existing records and earlier gates are preserved. Migration connections now close explicitly, including on failure, preventing Windows temporary-database cleanup failures.
- A strict Architect contract binds one matched offer, evidence/client excerpts, scoped deliverables, testable Given/When/Then criteria, architecture, milestones, client questions, and proposed price. Safety/automated/quoted-thread text cannot establish client scope or answers. Unsupported work is reduced or declined.
- Ten private artifacts per immutable version: scope, acceptance criteria, architecture, plan, quote, client questions, self-contained builder prompt, client-facing proposal, structured payload, and thread snapshot. Repeating unchanged input preserves decisions; changes require a human reason and a new version. Missing files can be restored; altered files are never silently overwritten.
- Explicit human currency, hourly rate, offer range, stack, and delivery capacity. Defaults leave rates/ranges/capacity unknown. Price is estimated hours times configured rate, with the offer minimum and a refusal above the maximum. Payment terms are 50% upfront and balance on delivery via Wise; change requests need a separate approved estimate. No payment integration was added.
- Managed G4 review verifies the latest version, readiness, exact artifacts, current sources/G1, identity, configuration, and thread. Approval advances to spec_approved. A proposal export alone does not mean quoted; the human records an actual manual handoff separately. No send transport was added.
- Client acceptance requires an explicit exact excerpt in the latest captured real reply from the known public contact, identifying the current version or quote amount. Conditional or ambiguous acceptance cannot advance. Later real incoming messages block a build until fresh review. Acceptance starts no build.
- Optional deep-tier Architect runner receives bounded, staged context for one lead. The agent remains proposed, with no tools or budget; no live model invocation occurred. Constitution, guard code, permission baseline, and existing volume limits remain unchanged.
- Five new synthetic contract evals; an offline end-to-end demonstration in scripts/demo_solution.py. Operator instructions are in docs/solution.md.

## Validation

- 220 regression tests passed, including 32 specification-focused tests covering source integrity, pricing, missing inputs, revision history, stale approvals, manual handoff, suppression, dry-run, CLI review, and acceptance constraints.
- 25/25 deterministic contract cases passed. These are not model quality measurements.
- Generated instructions and approved-permission baseline checks passed.
- The synthetic demo reached client_accepted through simulated human G4, manual handoff, and captured acceptance. No real message, network/model connection, payment, or build occurred.
- The v0.5.0 wheel built and installed in a fresh temporary virtual environment. Outside the source checkout, the installed CLI passed all 25 evals, initialized schema v5 with private solution configuration, verified bundled Architect/workflow contracts and the operator guide, and passed generated-instruction synchronization. The final post-cleanup-fix regression run again passed all 220 tests.

## Remaining configuration and boundaries

Real pricing, delivery capacity, sender identity, actual client answers, and human G4 review remain required before a live quote. Model execution additionally needs activation, verified model mappings, authentication, approved budgets, and an independently enforced per-call quota.

Human G4 remains responsible for semantic evidence support, realistic estimates, actual offer fit, useful questions, sufficient acceptance criteria, and understandable terms. Wording-based acceptance checks are intentionally conservative and may require a clearer client confirmation. Exported copies cannot be recalled; operators must deliver only the current approved proposal.

Accepted specifications cannot be edited through this phase's drafting path; changes after acceptance need a future change-request workflow. Configuration/evidence changes can invalidate accepted records and require operator resolution. This phase implements no Builder dispatch or client repository creation.

Phase 6 (Builder, independent QA, dummy-project proof, and G5) has not started. Stop here for human phase-boundary approval as required by the master prompts and AGENTS.md.
