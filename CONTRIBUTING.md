# Contributing

Read `core/constitution.md`, `AGENTS.md`, and `docs/implementation-plan.md`, then the guide for the workflow you are changing. Keep private state outside the engine. All workflow agents remain proposed until independently activated by a human.

Use Python 3.11+ and Git. Install with `python -m pip install -e ".[dev]"`, then run:

```text
python -m pytest
python -m ruff check core adapters scripts build_support.py --select F
python -m core eval
python -m core render --check
python -m core guard
python scripts/check_release.py
```

Edit neutral instruction sources and regenerate vendor files with `python -m core render`. Preserve deterministic regression cases. Never edit the constitution or guard implementation as an agent, weaken gates, raise permissions or budgets, or approve your own changes. Human review is required at phase boundaries and before protected changes are applied.

Explain behavior changes, test evidence, and limitations in a pull request. Use a draft PR initially. Do not include credentials, private captures, generated client repositories, or operational databases. See [security setup](docs/security.md) for required GitHub branch and environment protections.
