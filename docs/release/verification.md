# Publication candidate verification

Reviewed on 12 December 2026 for version 0.8.1. At review completion, no initial engine commit, remote, GitHub publication, live model invocation, outbound message, or real client delivery had been made.

## Fixes completed

- Close CLI SQLite connections explicitly rather than relying on garbage collection.
- Reject linked private artifact components, credential-file destinations, and Windows reparse points; validate individual outgoing artifact paths before writing.
- Reject oversized UTF-8 build and independent-QA files before creating repositories or executing commands.
- Clean unused imports while preserving public contract re-exports and entity validation.
- Add public contribution/security guides, changelog, publication inventory checks, release checklist, and Windows/Linux Python 3.11/3.13 CI checks. Existing approval gates and the protected human-review CI job remain in place.

## Evidence

- Full collected suite: **319 passed, 1 skipped**, 448.46 seconds. Two additional regressions were added after collection. Focused rerun: **6 passed, 2 skipped**, covering private paths, connection closure, and linked outgoing artifacts. At that review, the combined inventory had **322 tests: 320 passing and 2 skipped**. Both skips require symlink-creation privileges absent on this Windows account; Linux CI retains the real link tests.
- Deterministic evals: **55/55**, zero model calls. These measure contracts, not model quality.
- Ruff F checks, Python 3.11 syntax parsing, generated-instruction synchronization, and permission-baseline checks passed. The no-diff guard result does not constitute human approval of this uncommitted initial repository.
- Wheel and source distribution built successfully through the installed setuptools backend. Wheel installation outside the source checkout passed initialization, chat readiness, all 55 evals, rendering, and permission checks in a fresh virtual environment.
- A disposable source-carrier repository was cloned locally and bootstrapped offline into a fresh environment; private initialization, chat instructions, all evals, and report generation passed. This was the same machine using host-installed dependencies, not a fresh-machine or live-provider acceptance test.
- The synthetic chat workflow stopped at human G1 with zero background model calls.
- The publication inventory rejected no private paths and found no strong credential-pattern matches. Archive path checks passed. This is a bounded scan, not a guarantee against every secret format. Reproduce it with `scripts/check_release.py` and review the source inventory before committing.

## Owner handoff

The owner subsequently confirmed the [MIT license](../../LICENSE), copyright 2026 Muhammad Hashim, approved the reviewed source and initial commit, and selected private publication to `50022005/OutreachPipeline`. The installed hook remains enabled; its approval assertion records the explicit owner instruction, not agent self-approval. Follow the [publication checklist](../release-review.md) and configure independent GitHub review protections before relying on CI.

Business identity, target preferences, pricing, and optional integrations belong in private operator configuration. Standalone agents remain proposed with no approved budgets. Optional live two-runner acceptance, a physical fresh-machine trial, and GitHub-hosted CI execution remain pending; the current-chat workflow requires none of those runner credentials.

## Initial GitHub publication check

The first hosted checkout exposed a publication inventory defect: an unanchored `builds/` ignore rule omitted `core/builds/`, although archive-based checks included it. The private-state directory rules are now root-anchored, and the release scanner rejects Python source omitted by Git. A fresh Git-fixture regression reproduces the original failure and passes with the corrected rule. Actual Git checkout CI must pass before treating publication checks as complete. The current test inventory includes this additional regression.
