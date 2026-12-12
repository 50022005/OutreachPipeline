# Foundation enforcement boundaries

The constitution was bootstrapped with Phase 1 approval. Later constitution/guard changes belong to the human operator. Generated vendor files are derived from neutral specs and must pass the synchronization check.

The engine enforces invariants through its Python services and SQLite transactions. It is not a security sandbox for a hostile process with write access to engine code, the database, or the operator's account. A process with such access can change code, disable hooks, drop SQLite triggers, or forge human review commands. Do not give workflow agents that access.

## Machine configuration

- Keep engine code/guard paths read-only to execution accounts using OS ACLs or separate users/containers. A same-user chmod/read-only bit is insufficient isolation.
- Keep private database, .env, authentication, and approval authority accessible only to the operator/service. Stage only the files each agent needs. Never point a generic runner at the engine or all private state.
- Use provider/proxy-enforced per-call token quotas. The engine refuses CLI dispatch without the operator's explicit quota configuration. A timeout cannot prevent a provider from spending tokens after a disconnected call.
- CLI process termination is best effort; on timeout, usage is unknown and the entire reservation remains charged. Provider quotas must cover descendant/background work as well.
- Review generic runner argv and capabilities against installed local help. The generic adapter can launch the configured executable; it cannot make an arbitrary third-party executable safe.

## Git hosting configuration

The repository includes a pre-commit hook and CI template. Before relying on CI, configure the `pipeline-human-review` environment with required reviewers, prevent self-review, require status checks and owner approval, and protect the default branch against direct pushes/bypass. Add CODEOWNERS protection for the constitution, guards, workflow files, agent sources, configuration, generated files, and CI itself.

The PR guard job waits on that environment. A local `--human-approved` flag is only an assertion by a trusted operator. CI files within an untrusted change can themselves be edited; enforce the trusted guard version through organization rules or a protected reusable workflow outside agent control. The template alone does not establish that trust.

`pipeline guard` without a diff validates registry permissions and generated files only. `--staged` checks index contents and `--base-ref` compares committed changes against an explicit trusted base. The engine does not silently stage files or commit code.

## Implemented workflow boundaries

Outreach validates evidence, identity, opt-out text, suppression, limits, and manual export/confirmation; it has no sending transport. See [outreach](outreach.md) and [inbox](inbox.md). Builds require an accepted specification and a separate repository; QA command execution requires a reviewed plan and explicit opt-in. See [builds](builds.md). Same-account checkouts are not an OS sandbox. G5 and a separate human product trial remain required before delivery. Deployment is not authorized by any generated artifact.
