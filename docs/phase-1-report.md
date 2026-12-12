# Phase 1 report

Completed 2026-12-01 following explicit Phase 1 approval.

## Delivered

- Python package and CLI; separate engine/private-state/workspace paths; idempotent initialization and SQLite migration v1.
- Workflow records, evidence, approvals, audit events, suppression, runs, token ledger, versions, proposals, builds, and QA tables.
- Explicit state transitions; G1–G5 approvals; email/evidence/spec content binding; append-only approval/audit records and permanent suppression; manual-send confirmation safeguards and scheduling helpers.
- Transactional token reservations at run/project/day/week levels, warnings, measured/estimated settlement, unknown-cost reporting, and a persistent stop after quota overrun.
- Runner discovery, verified Codex argv, configurable verified adapters for other CLIs, capability/model selection, bounded schema repair/fallback, input size/path limits, explicit independence exclusions, and opt-in paid smoke tests.
- Eleven neutral proposed agent contracts, vendor instruction generation, registry permission baseline, pre-commit guard, CI template, and security boundary documentation.
- Git repository initialized locally and `.githooks` configured as the hook path. No files staged, commits made, or remote configured. Installation required an approved unsandboxed command after the sandbox account's differing ownership prevented normal Git access; trust was scoped to this repository for that command only.

## Validation

- **55 deterministic tests passed**, including concurrent reservations, gate bypass attempts, stale approvals after edits, suppression, negative replies, send caps/spacing, retry exhaustion, proposed-agent execution refusal, staged guard checks, and offline initialization.
- Generated-file synchronization and permission-baseline checks passed.
- Built a wheel without downloading dependencies. Installed it in an isolated temporary virtual environment, then verified the installed entry point, private initialization, doctor, and generated-file checks outside the checkout.
- Tests and installation created only synthetic private state in temporary directories. The operator's default PIPELINE_HOME was not initialized.
- Pytest's default pre-existing temp folder was inaccessible under the sandbox account; tests passed using a fresh uniquely named directory under the permitted system temp root.

## Configuration and later work

No paid model invocation, company research, email, deployment, or client build was performed. Model IDs, budgets, provider/proxy-enforced per-call quotas, authentication, and agency contact details remain unset. Cost-denominated limits and vendor-specific live usage verification are not enabled; unknown cost remains explicitly unknown.

Codex is installed, but its authentication status check could not resolve a home directory in this sandbox. Claude/Gemini are unavailable on PATH, so their argv templates and live behavior remain unverified. Cross-runner smoke testing requires at least two configured runners.

Local guard flags are not identity verification. The machine owner must configure OS ACL isolation and Git-host branch/environment protections; see security.md. Independent QA execution and code artefact binding are later Build/QA work, before real delivery. Agent-specific domain schemas/evals and higher-level review screens arrive in their respective workflow phases; proposed agents cannot run.

Phase 2 is the lead engine: Scout, Qualifier, G1 review, and a dry-run on ten real companies. Both source prompts require human approval before starting it.
