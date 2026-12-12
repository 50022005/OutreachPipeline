# Codex runner verification

Inspected locally on 2026-12-01: `codex --help`, `codex exec --help`, and `codex login --help`.

Verified non-interactive invocation: `codex exec`; prompt stdin via `-`; concrete model via `--model`; read-only sandbox via `--sandbox read-only`; schema via `--output-schema`; event stream via `--json`; final response via `--output-last-message`; no persisted session via `--ephemeral`; ignore user configuration via `--ignore-user-config`; non-Git staged work directory via `--skip-git-repo-check`.

The adapter uses argv arrays and does not invoke a shell. It omits broad permission/sandbox bypass flags. It does not load pipeline .env into the process environment.

Help exposes `codex login status` for a read-only authentication check; presence on PATH is not authentication. No available model list or hard total-token flag was verified. Authentication, model IDs, usage-event semantics, and an actual external per-call quota require operator verification before paid execution. Usage parsing recognizes `turn.completed` JSON events with integer input/output counts, summing all such events; absent usage retains the conservative reservation.

No model task was invoked during setup.

The attempted read-only `codex login status` check failed with `Could not find home directory` in the execution environment. Authentication remains unverified; this is not evidence of an unauthenticated account.
