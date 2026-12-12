# Initial GitHub publication review

On 12 December 2026, Muhammad Hashim approved the reviewed changes, the MIT license, and an initial commit, then selected `50022005/OutreachPipeline` with private visibility. Hosting protections still need to be configured independently.

## Owner decisions

- Approved license: [MIT](../LICENSE), copyright 2026 Muhammad Hashim.
- Approved destination: `50022005/OutreachPipeline`, private.
- Configure required reviewers and prevent self-review on `pipeline-human-review`; require status checks, protect the default branch, and add CODEOWNERS using actual trusted handles. See [security](security.md).
- Make the initial commit through the installed hook using the explicit owner approval recorded above. This does not authorize future changes without review.

## Verification

Run the full tests, 55 deterministic evals, Ruff F checks, generated-file synchronization, and the permission guard. Build wheel and source distribution; inspect archive contents for private artifacts. Run `scripts/check_portability.py --source-archive <trusted-sdist>` for the offline same-host clone/bootstrap check.

Run `python scripts/check_release.py --artifact <wheel> --artifact <sdist>` to inventory Git's publishable files, reject common private paths, scan strong credential patterns, and hash the reviewed source inventory and archives. This scan cannot establish the absence of every possible secret; review the source and ignore rules too.

Offline deterministic checks establish engine mechanics, not model quality, delivery quality, or provider performance. The clone check uses host-installed dependencies in a fresh virtual environment. It does not establish fresh-machine compatibility. CI is prepared for Windows and Linux but has not run on GitHub before publication.

The optional two-runner profile needs separately configured credentials, verified models, external quotas, and approved budgets. It is not required for a user to open this folder in a new Codex chat and use the chat workflow.

The owner separately authorized the initial commit and private GitHub publication. No outbound message, model purchase, client build, delivery, or deployment is authorized by this release review.
