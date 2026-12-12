# Foundation regression checks

Run `python -m pytest`. These deterministic checks cover gates, suppression, state transitions, budgets, retry bounds, routing independence, context isolation, generated instructions, and guard enforcement. They do not measure LLM agent quality.

Each agent's domain evals must be added and passed before activation in its workflow phase. A paid cross-runner smoke test is opt-in through `pipeline doctor --smoke --allow-external` after configuration.

Phase 2 adds `pipeline eval`: ten deterministic Scout/Qualifier contract cases (three normal and two adversarial each). Source snapshots and assessments in these fixtures are synthetic. This command works from a packaged installation without pytest or model credentials.

Phase 3 adds five Outreach Writer contract cases, for fifteen total. Broader outreach tests cover revision/approval binding, private CSV export, concurrent capacity reservations, suppression, confirmation, and scheduling. The synthetic demo script is `scripts/demo_outreach.py`.

Phase 4 adds five Reply Triage cases, for twenty total. Inbox tests use synthetic RFC822/MIME messages, temporary Maildir files, and a fake IMAP server to verify correlation, quoted-text handling, suppression, G3, thread headers, readonly polling, UID recovery, and credential redaction. No mailbox/model connection is needed for these checks.
