# Reporting and supervisor briefs

The normal interface is the current chat: ask for “this week's pipeline status”, “where are we stuck?”, or “continue outreach”. No second model or model/API configuration is required. The assistant runs deterministic reports and explains them using the existing conversation. See docs/chat-workflow.md.

```text
python -m core report funnel
python -m core report tokens
python -m core report daily --format markdown
python -m core report weekly --format markdown --save
python -m core report supervisor --stuck-hours 48
```

`--since`, `--until`, and `--as-of` accept ISO dates or timezone-aware timestamps. Date-only input means UTC midnight. Intervals include the start and exclude the end; future ends and ambiguous naive timestamp input are rejected. Weekly defaults to the seven days ending at the cutoff, daily/supervisor to one day, and funnel/tokens to all recorded history. JSON is the default; Markdown briefs are short summaries with at most ten displayed alerts and the complete facts retained in JSON.

Reports read a consistent SQLite snapshot. They do not read `.env`, raw lead folders, private mailbox contents, provider credentials, or work repositories. Saving is explicit; it writes immutable private Markdown/JSON under PIPELINE_HOME/reports. Repeating an identical fixed-as-of snapshot reuses its ID. Changed artifacts cannot be overwritten. Dry-run never saves, launches a model, or reserves tokens.

## Funnel definitions

Activity counts first recorded stage reach per distinct lead within the interval: scouted, qualified, approved (G1), initially sent, real reply, interested, quoted, delivered, won. The report separately gives lifetime reaches before cutoff and current state counts at read time. These are different views: activity in a week is not necessarily a monotonically decreasing conversion funnel. Later states never fabricate earlier events, and suppression does not erase recorded history.

Scouted uses scout-intake membership and the lead's recorded creation timestamp. Qualified/interested/won rely on timestamped transitions. G1 uses actual recorded approval decisions. Sent uses the initial confirmed-send record, never a draft/export/follow-up count. Quote/delivery use recorded handoff receipts or stage transitions. Incomplete legacy history is not silently reconstructed from the latest state.

Reply rate counts unique contacted leads whose first initial send falls within the interval and who have a captured linked real reply after that contact and before cutoff. Multiple replies count once. Automatic absence/reply notices and hard/soft bounces are excluded; real stop/decline replies count as replies while retaining their permanent suppression effect. Missing contacted cohorts give null, not a fabricated zero rate. Unlinked/legacy replies without captured provenance are not counted as verified replies.

Time per stage reports means/medians over completed timestamped wall-clock spans whose exits fall within the interval. It is not working time or a delivery estimate. Missing/mismatched transition history leaves a current stage age unknown. Current status counts are live metadata, not a historical reconstruction at a past cutoff. Read the interval/current-state labels when comparing old snapshots.

## Tokens, costs, and provenance

Runner calls now capture the requested tier, registered workflow/version, actual staged prompt byte count, and hash of validated output. Existing runs without this metadata remain explicitly unrecorded; current registry settings are not used to invent historical tiers/workflows. Groups show agent, workflow, tier, outcome, runner, and model.

Measured usage is separated from conservative estimated/reserved charges. Unknown usage retains its reservation under the existing ledger policy, including failed/unknown calls. Known cost subtotals are grouped by recorded currency; missing costs/currency stay unknown. No USD or other currency is assumed for legacy ledger scalars. A total requires complete costs and one known currency. Cost per qualified/replied/delivered outcome is recorded workflow model spend in the interval divided by first reaches of that milestone in the interval. It is neither a causal acquisition-cost estimate nor total business/project cost. Missing provenance/cost/currency or a zero denominator yields null.

The current hosted Codex chat is **not metered by the local ledger**. Its usage/cost are unknown here, not free or zero. Local token ceilings apply to the optional separately launched runners, not this already-open conversation. Chat task records do not masquerade as quota-enforced model calls.

Budget views mirror the existing charged-token policy at run, project, UTC day, and UTC week levels. At 80% they warn, at/above the configured cap they flag human attention, and over-reservation events are critical. Unconfigured limits remain labeled unconfigured; reporting does not change them, dispatch policy, agent activation, or spending authority.

## Supervisor behavior

The deterministic brief flags old recorded stage ages, recorded gate backlog/rejection, failed model attempts, reservation overruns, repeated identical validated outputs, large context growth, and retained unknown-usage charges. Repetition is a possible loop, not proof of a defect. Context sizes are bytes, not guessed tokens. Recurring failures can suggest a Forge investigation but never register or activate an agent.

Gate backlog uses the latest recorded decision/revision, not a content revalidation. The brief explicitly labels this limit; export/send/build/review services still perform authoritative current-source and fingerprint checks. A report never approves a gate, claims a client accepted a price, triggers a send, widens a budget, or changes a rule.

`--run-agent --allow-external` optionally adds a separate referenced Supervisor narrative after human activation, verified mappings/authentication, externally enforced quotas, and approved budgets. Its facts must cite supplied metric IDs, and its narrative cannot replace deterministic critical alerts. The default brief/current-chat explanation needs none of that setup. No scheduled report or standing alert is created merely by running a brief.

## Portability profiles

Open the cloned folder in Codex and use the chat workflow. Ordinary `init`, `assist`, report, manual-input validation, and deterministic evals need no external model runner. The generated AGENTS.md contains the workflow entry point. On a new installation the assistant can install declared Python dependencies and initialize private state within host permissions, then ask only for missing business information needed next.

```text
python -m core report portability
python -m core doctor --smoke --allow-external --require-runners 2 --runner codex --runner gemini
```

The second command is an optional standalone-runner acceptance test, not chat onboarding. It preflights every selected runner before any paid invocation, requires distinct implementations/executable paths, and gives each the same schema/task with existing reservation/retry/quota controls. Duplicate aliases, missing mappings/authentication/budgets/quotas, or insufficient runners fail without invoking a model. Dry-run neither authenticates nor spends. Successful calls on one host do not establish a fresh-machine test.

`scripts/check_portability.py --source-archive <trusted-source-distribution.tar.gz>` tests a real local fresh clone in a temporary virtual environment using host-installed dependencies. It initializes private state, checks chat entry points, runs all deterministic cases, and renders reports. A disposable source-carrier commit is used because the live engine still requires its human-reviewed initial commit. It never commits the live engine, claims a new physical machine, or fabricates two live providers.

The original standalone two-runner/fresh-machine acceptance remains pending separate setup and execution. That does not block the user-requested current-chat workflow. No human gate, permission, budget, authentication, or protected guard is weakened to accommodate either profile.
