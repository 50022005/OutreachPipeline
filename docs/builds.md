# Accepted builds, independent QA, and G5

Phase 6 builds only from the current G4-approved specification and recorded client acceptance. Project source lives in a fresh standalone Git repository under `PIPELINE_WORKSPACE/<build-id>/`; private correspondence, approvals, execution logs, and QA reports stay in `PIPELINE_HOME`. `pipeline init` applies schema v6 to existing homes.

## Build a reviewed specification

```text
pipeline build <lead-id> --dry-run
pipeline build <lead-id> --input builder-manifest.json --dry-run
pipeline build <lead-id> --input builder-manifest.json
pipeline qa <lead-id>
```

Without input, `build` reports readiness or the existing build. It does not invent a project or launch a model. The strict manifest contract is `workflows/stella-outreach/schemas/build.json`: accepted lead/spec IDs, complete UTF-8 file contents, approved milestone IDs with one assignment per file, tests mapped to every acceptance criterion, summary, reasons, and proposed change requests. Include README.md and .env.example containing placeholders only. The engine writes the accepted-spec/criterion handoff and change_requests.md and makes a local commit for every milestone. It does not execute generated code while importing it.

File manifests cannot escape the allocated repository, supply Git control files/symlinks/credential files, replace engine handoffs, or contain recognized secret material or explicit live-environment reads. Inputs are bounded to 200 files, 100KB per file, and 500KB combined generated content. Current support is text-based projects; binary assets and larger projects need a separately reviewed extension. Agent tools, permissions, and budgets remain unchanged.

Unchanged imports preserve the same repository and history. Before any later operation the engine checks the complete repository content, clean Git status, current commit, current G4, and client acceptance. Unexpected files, code edits, configuration/source changes, or later client correspondence stop progression. Keep the recorded repository immutable between imports; run the product in the clean QA checkout or another copy. Git metadata is excluded from the content scan, and code is never copied from private `.env` files.

Filesystem and Git changes cannot roll back with SQLite. If a write/commit fails, the engine preserves partial files and rolls back database changes. It refuses to overwrite an occupied unrecorded repository path; reconcile it manually before retrying. Each build revision keeps its payload, commit, tree hash, reason, and actual runner provenance in private state.

## Execute independent QA

```text
pipeline qa <lead-id> --plan reviewed-qa-plan.json --dry-run
pipeline qa <lead-id> --plan reviewed-qa-plan.json --allow-execution --note "Reviewed commands and approved execution in this environment"
```

The plan contract is `workflows/stella-outreach/schemas/qa_plan.json`. Supply independently authored QA text files in `files`; the engine stages them outside the Builder's checkout. Every check declares an ID, category, argv array, criterion IDs, and timeout of at most 60 seconds. The first check must perform clean setup/install following the README. All nine categories are required: clean_install, unit, integration, e2e, edge, security, dependency_audit, lint, and types. Every acceptance criterion needs an e2e check using a separately staged QA file. Use `{python}`, `{node}`, or `{git}` as the executable and `{qa}/<path>` to address those staged files; no shell command strings are accepted. Other arguments are literal. A human supplies/reviews the plan and test code independently of Builder claims. Builder cannot supply the independent QA suite. Both project source and staged QA files must remain unchanged during checks.

Explicit execution permission is required because these commands run project code. The engine clones the recorded commit without hardlinks into a fresh temporary checkout, disables Git hooks, filters inherited credentials/profile variables, blocks direct private-state/engine/credential arguments, and supplies no `.env`. It captures exit status, bounded report output, reproduction argv, source integrity, and a manual checklist. All checks must actually exit successfully; a model cannot turn failed execution into a pass. Output is escaped in the Markdown report; full structured observations are stored beside it. Coverage remains unmeasured unless the chosen test command reports it; the engine does not invent a percentage.

A local checkout and filtered environment are **not an OS security sandbox**. Run untrusted projects only in an operator-controlled restricted OS/container environment. Arbitrary project code can access whatever that OS account permits, reach the network, or spawn child processes; the engine's timeout and credential-pattern checks cannot prevent all of those actions. No containment or network-isolation guarantee is claimed. The explicit execution opt-in approves the reviewed commands, not a deployment, payment, or contact action.

Round reservations and an audit entry precede execution. Concurrent invocations cannot repeat the same round. An interrupted job stays reserved and requires human reconciliation; the engine never silently retries commands with unknown effects. Completed results are immutable and tied to the commit and plan. Reports are under `leads/<lead-id>/qa/round_<n>/report.md` with results.json. The clean checkout is retained for operator inspection. Temporary checkouts/logs are not deleted automatically.

## Repair loop

```text
pipeline build <lead-id> --input repaired-manifest.json --reason "Address QA failures in round 1"
pipeline qa <lead-id> --plan reviewed-qa-plan.json --allow-execution --note "Reviewed repaired project checks"
```

Repairs require a failed QA round, the same accepted specification, a full replacement file manifest, and a human reason. Removed generated files are removed only inside the owned repository and recorded in Git. Replacing a failed plan on the same commit cannot relabel it as passed. Maximum three rounds are allowed across the build; a third failure records escalation and blocks more Builder calls and repairs. No command resets the attempt limit.

The optional Builder runner uses `build <lead-id> --run-agent --allow-external`; QA model review additionally uses `qa ... --run-agent --allow-external`. Both remain proposed until human activation, verified mappings/authentication, enforced per-call quotas, and budgets exist. They produce typed JSON in separate read-only staged contexts. Builder receives only this accepted task and repair evidence; QA receives committed source and actual observations, and excludes **both** the Builder runner and model. Missing independent capacity fails closed. Model QA can veto, never override failed command evidence. No live model call has been tested.

## Human G5 and manual delivery

```text
pipeline review builds --build-id <build-id>
pipeline review builds --build-id <build-id> --tried --decision approved --note "Describe actual product trial and QA review"
pipeline build <lead-id> --export
pipeline build <lead-id> --confirm-delivered --note "Describe actual manual handoff of the approved archive"
```

After trying the product yourself, `--tried` records a human attestation bound to this exact code and QA report. G5 approval requires that trial, passed current QA, accepted scope, and unchanged source/report artifacts. This single-operator CLI records an assertion; it does not authenticate human identity. Protect terminal/database access independently from agent processes.

Export creates a private source ZIP containing the tested project and handoff documents, excluding Git internals and private thread/operational state. It neither contacts a client nor deploys anything. Only a separate actual-manual-delivery confirmation advances to delivered; the engine verifies G5 and the archive checksum again. New code/report/source/thread changes invalidate old approval or block delivery. Exported copies cannot be recalled. Payments, deployments, and external contact retain their own human gates.

## Dummy proof and limits

`python scripts/demo_build.py` creates a synthetic accepted lead and a real local standard-library Python CSV application, commits two milestones, and executes a separately authored nine-category QA plan in a fresh clone. It tests exact CLI output, decimal totals, empty/malformed/large/wrong-type inputs, and formula-like region rejection. Its dependency audit verifies a standard-library-only inventory; it does not claim runtime vulnerability advisory coverage. Its types check verifies Python annotations and runtime type contracts; no static typechecker was available or is claimed. These limited sample checks are visible for human G5 review; choose the actual project's appropriate tools, dependency advisories, coverage, lint and static types where applicable.

The demonstration stops at qa_passed. It never fabricates a human product trial or G5 approval and starts no client build, model call, payment, deployment, or client contact. Integration tests exercise simulated G5/delivery receipts separately to verify enforcement. Read the generated report, try the dummy product, and approve G5 only if satisfied.
