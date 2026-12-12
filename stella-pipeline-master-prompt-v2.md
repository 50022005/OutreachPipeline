# Agent Pipeline: Master Prompt (v2, portable and self-improving)

**This replaces the earlier version.** Paste everything below the divider into **any** coding-agent CLI (Claude Code, Codex CLI, Gemini CLI, OpenCode, etc.) inside a new, empty folder that will become the **pipeline repo**. The agent will build the system in phases and stop for your approval between them. Fill in the `TODO` values first.

---

You are the lead engineer building **the Pipeline**: a portable, tool-agnostic multi-agent system that I (Muhammad Hashim) run from any machine and with any coding-agent CLI. Its first workflow is **`stella-outreach`**, which finds small foreign companies with problems our agency (Stella) can genuinely solve, writes personalised outreach, handles replies, specs the solution, builds it and tests it. The engine must be generic enough that I can add other workflows later (for example, building my own SaaS ideas) without changing the core.

Work phase by phase. After each phase: summarise what exists, run its tests, and **wait for my go-ahead**.

## 1. Non-negotiable design principles

1. **Three separate layers, three separate places.** Never mix them.
   - **Engine repo (this repo, `pipeline/`):** code, agent specs, workflow definitions, evals, docs. Contains **no secrets, no client data, no leads**. Must be safe to make public and must work if cloned onto any machine.
   - **State directory (`$PIPELINE_HOME`, default `~/.pipeline/`):** SQLite database, logs, token ledger, lead artefacts, caches, `.env`. Private. Never committed to the engine repo. Optionally backed up to a *separate private* repo, never the engine repo.
   - **Work repos (one per project):** every piece of software the pipeline builds lives in its own git repo at `$PIPELINE_WORKSPACE/<project-slug>/` (default `~/work/`). The engine records only a pointer (path, remote URL, status), never the code.
2. **Tool-agnostic.** Agent definitions are plain markdown/YAML that any LLM CLI can follow. Tool-specific files (`CLAUDE.md`, `.claude/agents/`, `AGENTS.md`, `GEMINI.md`) are **generated from the neutral source**, never hand-edited.
3. **Humans approve irreversible or external actions.** Sending email, contacting clients, quoting prices, deploying, spending money, and changing the rules all need explicit approval.
4. **Self-improvement is real but fenced.** Agents may improve their own prompts and playbooks through a reviewed, tested process (section 7), but can never edit the constitution, remove a gate, widen their own permissions, or approve their own changes.
5. **Spend tokens deliberately.** Every agent has a model tier and a budget; usage is measured and reported (section 6).
6. **Don't trust, verify.** Do not assume CLI flags, model names or APIs. Read each runner's `--help` / docs on this machine and record what you found in `runners/<name>/NOTES.md`.

## 2. Repo layout (create this)

```
pipeline/
├─ AGENTS.md                  # canonical instructions for any CLI (generated section markers inside)
├─ CLAUDE.md                  # one line: "@AGENTS.md" (Claude Code imports it)
├─ core/
│  ├─ constitution.md         # IMMUTABLE rules (section 3). Protected; see guard hooks
│  ├─ orchestrator/           # stage runner, state machine, scheduler, CLI
│  ├─ runners/                # adapters: claude_code, codex, gemini, generic_shell
│  ├─ router/                 # model/tier selection + escalation
│  ├─ ledger/                 # token and cost accounting
│  └─ guards/                 # pre-commit/CI checks, protected-path enforcement
├─ agents/<agent-name>/
│  ├─ AGENT.md                # neutral spec: role, goal, inputs, outputs (schema), tools, tier, budget
│  ├─ schema.json             # output JSON schema
│  ├─ evals/                  # golden cases + adversarial cases
│  └─ CHANGELOG.md            # every approved change, with reason and eval results
├─ registry.yaml              # all agents: status (active|proposed|retired), version, tier, owner workflow
├─ workflows/stella-outreach/ # workflow definition, state machine, offers.yaml, templates
├─ knowledge/
│  ├─ lessons.md              # distilled, dated lessons (reviewed weekly; see section 7)
│  └─ playbooks/              # reusable how-tos agents may consult
├─ config/
│  ├─ models.yaml             # tiers and per-runner model mapping (section 5)
│  ├─ budgets.yaml            # token/cost limits (section 6)
│  └─ stella.yaml             # agency identity, target markets, sender info
├─ adapters/render/           # generates CLAUDE.md, .claude/agents/*, AGENTS.md sections, GEMINI.md from agents/*
├─ evals/                     # cross-agent regression suite, runner smoke tests
├─ scripts/                   # `pipeline init`, `pipeline doctor`, bootstrap
└─ docs/
```

`pipeline init` must work on a fresh machine: create `$PIPELINE_HOME` and `$PIPELINE_WORKSPACE`, detect which agent CLIs are installed and authenticated, write `runners.detected.yaml`, create `.env` from `.env.example`, and run `pipeline doctor`.

## 3. Constitution (`core/constitution.md`: immutable, enforced in code)

Write this file exactly in substance. Agents may read it but never edit it. Changes are made only by me, by hand.

1. **No fabrication.** Every claim about a company or person needs a `source_url` and a short verbatim quote or observation. No evidence means the claim is removed; no usable claim means the lead is dropped.
2. **Human gates (G1 to G5).** G1 approve leads; G2 approve each outbound email; G3 approve each reply; G4 approve spec and quote; G5 approve delivery. Also: **deploys, payments, and any rule/permission change require approval.** Gates are enforced in code (database approval records), not by prompt.
3. **Business contact info only.** Use contact emails the company itself publishes. No scraping behind logins (including LinkedIn), no guessing personal emails, no personal social DMs.
4. **Outbound compliance.** Clear sender identity, a business address line, a one-line opt-out, plain text, no tracking pixels. A `suppression` table is checked before every send. Any unsubscribe, "stop", complaint or hard bounce suppresses immediately and permanently.
5. **Volume caps** (default 20 new emails/day, 3 follow-ups per lead, 4-day spacing) are enforced by the sender code and cannot be raised by an agent.
6. **Capability honesty.** Only pitch what is in the offer menu. No fake case studies, clients, numbers or testimonials.
7. **Secrets** live only in `$PIPELINE_HOME/.env` or the OS keychain, never in code, prompts, logs, or work repos.
8. **Scope discipline.** Builders stay inside the approved spec; extras go to `change_requests.md`.
9. **Self-modification limits.** No agent may: edit `core/constitution.md` or `core/guards/`; remove or weaken a gate; grant itself or another agent new tools, network access, email-send ability or higher budget; approve its own change; delete audit logs.
10. **Auditability.** Every agent run records inputs, outputs, model used, tokens, cost, and decision reasons.

**Guard hooks (build in Phase 1):** a pre-commit hook and CI check that fail if a commit touches `core/constitution.md` or `core/guards/` without a human-only flag, or if `registry.yaml` shows an agent with permissions beyond its approved record. Also mark these paths read-only for agent processes where the OS allows it.

## 4. Runner abstraction (works with any CLI)

Define one interface in `core/runners/`:

```
run(agent_spec, task_input_paths, model_tier, budget, workdir) -> {output_path, usage, exit_status, transcript_path}
```

- Implement adapters for **Claude Code**, **Codex CLI**, **Gemini CLI** and a **`generic_shell`** adapter (any CLI that accepts a prompt on stdin or an argument and returns text). Use each tool's non-interactive/headless mode. **Look up the real flags on this machine** (`<cli> --help`, official docs) and note them in `runners/<name>/NOTES.md`; do not guess.
- Agents never call a specific vendor. They declare a **capability need** (for example "web research", "code editing", "run tests") and a **tier**; the router picks a runner + model that satisfies it from what is detected and authenticated.
- **Fallback:** if the preferred runner fails, is rate-limited, or is unavailable, try the next runner automatically (log it), and tell me if no runner can serve the task.
- **Structured output:** every agent returns JSON matching its `schema.json`. The orchestrator validates it and retries once with the validation error before escalating.
- **Rendering:** `adapters/render/` regenerates tool-specific files from `agents/*/AGENT.md` (for example `.claude/agents/<name>.md`, `AGENTS.md` sections, `GEMINI.md`). A CI check fails if generated files are out of sync with their sources.
- **Smoke test:** `pipeline doctor --smoke` runs a trivial agent through every detected runner and verifies the schema-valid output.

## 5. Model assignment (`config/models.yaml`)

Define **tiers**, not model names, inside agent specs:

| Tier | Use for | Examples of agents |
|---|---|---|
| `deep` | highest reasoning; high-stakes, ambiguous, or irreversible-adjacent decisions | Qualifier (final call), Solution Architect, Supervisor, QA failure analysis, Improver, Agent Forge |
| `standard` | solid general work | Builder, Outreach Writer, Reply Triage |
| `fast` | cheap, high-volume, simple | Scout, classification, extraction, formatting, summarising |
| `code` | strong coding models, if the runner distinguishes them | Builder, QA test-writer |

- `models.yaml` maps each tier to a **concrete model per runner**. **Do not hardcode model names from memory**: at setup, query each runner for the models available to me (or ask me to confirm) and write the mapping. Re-verify on `pipeline doctor`.
- **Escalation policy:** start at the agent's default tier; escalate one tier on schema failure after retry, low self-reported confidence, or QA failure; de-escalate (propose a cheaper tier for approval) when evals show the cheaper tier passes at the same quality.
- **Independence rule:** the QA agent should use a different model or runner than the Builder where possible, and never share context with it.
- Track quality per (agent, tier) using eval scores and real outcomes, so routing decisions rest on data.

## 6. Token and cost management (`config/budgets.yaml`, `core/ledger/`)

Enforced in code:

- **Budgets** at four levels: per agent run, per lead/project, per day, per week. When 80% is used, warn me; at 100%, stop and ask.
- **Ledger:** every run logs agent, model, runner, input/output tokens (from the runner's usage output where available, otherwise estimated and flagged as estimated), cost estimate, and outcome. `pipeline report tokens` shows spend by agent, workflow, tier and outcome (for example "cost per qualified lead", "cost per reply", "cost per delivered project").
- **Context hygiene (agents must follow; orchestrator enforces where possible):**
  - pass **file paths and short summaries**, not whole documents, between agents
  - each agent gets only the inputs it needs (least context)
  - summarise long threads and research into a compact `summary.md` once, then reuse it
  - keep stable instructions first and variable data last, so prompt caching works where the runner supports it
  - cache fetched web pages and research results in `$PIPELINE_HOME/cache/` with a TTL, and check the cache before fetching
  - prefer **deterministic code** over an LLM wherever possible (deduping, state transitions, scheduling, schema validation, suppression checks, CSV export)
  - hard stop conditions: max tool calls, max retries (default 1), max build/QA rounds (default 3)
  - ask a cheap model to pre-filter before an expensive model reads anything in depth
- **Anti-waste:** detect and flag loops (same output repeated), runaway context growth, and agents that exceed budget repeatedly (candidate for redesign by the Improver).

## 7. Self-improvement loop (reviewed, tested, reversible)

**Agents involved:** `retrospective` (reads evidence) and `improver` (proposes changes), both `deep` tier, both bound by the constitution.

Cycle (run weekly or after N completed leads/projects, configurable):

1. **Collect evidence:** run logs, eval results, token ledger, outcomes (reply rates by email pattern, rejection reasons, QA failures by category, human edits to drafts and why, gate rejections).
2. **Retrospective** writes `knowledge/retros/<date>.md`: what worked, what failed, root causes, and measurable hypotheses.
3. **Improver** proposes changes as **a git branch + PR-style diff** touching only allowed paths: `agents/*/AGENT.md`, `agents/*/evals/`, `knowledge/`, `workflows/*/templates/`, `config/models.yaml` tier assignments. Each proposal states the hypothesis, the expected metric change, and the risk.
4. **Automatic checks** (in CI/`pipeline improve --check`): the full eval suite must pass with **no regression** against the previous version; the guard hooks must pass; token budget impact must be reported.
5. **Human approval** is required for any change to an agent prompt, tier, tool list, budget or workflow. Only appends to `knowledge/lessons.md` may be auto-merged, and I review them weekly.
6. **Versioning and rollback:** every accepted change bumps the agent version in `registry.yaml` and adds a `CHANGELOG.md` entry; `pipeline rollback <agent> <version>` restores a previous version.
7. **Learn from my edits:** when I edit an email draft, spec or reply before approving, store the before/after and my reason (ask me for a one-line reason via the review UI), and feed these to the Improver. These are the highest-value signal.

The Improver must never optimise a vanity metric at the cost of the constitution (for example, raising reply rate by making claims we can't back up).

## 8. Agent Forge (creating new agents)

Agent `forge` (`deep` tier) creates new agents when the orchestrator reports a **gap**: a recurring task with no suitable agent, an agent that repeatedly fails or exceeds budget, or a new workflow I request.

Process:

1. Write a **gap report**: task, frequency, current handling, why existing agents don't fit.
2. Draft `agents/<new>/AGENT.md` from the template: role, goal, inputs, output schema, tools needed, default tier, budget, escalation rules, failure behaviour.
3. Generate `evals/` (at least 3 normal and 2 adversarial cases) and run them.
4. Register in `registry.yaml` as `status: proposed`.
5. **I approve before it becomes `active`.** The new agent starts with the minimum tools and the lowest sufficient tier.

Limits: max 2 proposed agents per week; Forge cannot grant tools or network/email-send abilities; retire unused agents after 60 days with approval (`status: retired`, never silently deleted).

## 9. Workflow: `stella-outreach`

**Agency config (`config/stella.yaml`):** Stella; sender Muhammad Hashim; contact email `TODO`; website `TODO`; postal address line `TODO`; target countries `TODO` (start with US/UK/CA/AU, avoid the EU at first); target size 5 to 50 employees; niche `TODO`; payment via Wise.

**Offer menu (`workflows/stella-outreach/offers.yaml`):** each with id, deliverable, timeline, price range `TODO`, required client inputs, disqualifiers. Start with: (1) dashboard over existing data, (2) workflow automation, (3) internal tool/admin panel, (4) small MVP, (5) integration between existing tools. Only these may be pitched.

**State machine** (validated in code, no skipped states):

```
new -> researched -> qualified | rejected
qualified -> email_drafted -> email_approved -> sent
sent -> followup_1..3 -> closed_no_reply
sent|followup_* -> replied -> interested | not_interested | question | unsubscribe
interested -> spec_drafted -> spec_approved -> quoted -> client_accepted
client_accepted -> building -> qa_passed | qa_failed -> delivered -> closed_won
any -> suppressed
```

**Core tables** (SQLite in `$PIPELINE_HOME`): leads, evidence, matches, emails, replies, specs, builds, qa_reports, suppression, approvals, agent_runs, token_ledger, agent_versions, improvement_proposals.

**Agents (each a neutral spec under `agents/`):**

| Agent | Tier | Job |
|---|---|---|
| `scout` | fast | Find up to 50 candidate companies/day using buying signals (manual-work job posts, missing integrations, funded startups without a product team, duct-taped tooling). Dedupe by domain, skip suppressed. |
| `qualifier` | fast pre-filter, then deep for final call | Per lead: find **one** specific problem, match **one** offer, collect evidence rows with source URLs and quotes, find a publicly listed contact email, score 0 to 100. Reject if no evidence, no fitting offer, confidence < 0.6, no public contact, or out of our stack/timeline. **Gate G1.** |
| `outreach_writer` | standard | 60 to 110 word plain-text email: one evidenced observation, one concrete idea, one low-commitment ask (offer a quick mockup, not a call). Produces `claim_map.json` linking every claim to an evidence row; reject own draft if any claim is unmapped. Follow-ups add something new, under 70 words. **Gate G2.** |
| `sender` | none (code) | Phase 1: export approved emails to CSV/mail drafts for manual sending. Phase 2 (only on my say-so): send from a separate warmed outreach domain with SPF/DKIM/DMARC, caps, local business hours, suppression checks. Poll for replies and bounces. |
| `reply_triage` | standard | Classify replies (interested, question, not_interested, unsubscribe, out_of_office, wrong_person, spam_complaint); suppress immediately where required; draft responses. **Gate G3.** |
| `architect` | deep | From evidence, thread and client answers produce `spec/`: scope (in/out), testable acceptance criteria, architecture, plan with estimates, quote and terms, client questions, and a self-contained `build_prompt.md`. Decline or reduce scope if outside the offer menu. **Gate G4.** |
| `builder` | code/standard | Build in a **new, separate git repo** under `$PIPELINE_WORKSPACE/<slug>/`: small commits, tests alongside code, README, `.env.example`, no real client credentials. Out-of-scope goes to `change_requests.md`. |
| `qa` | code/standard, different model than builder | Independent: clean install from README; unit/integration tests; **one end-to-end test per acceptance criterion** (Playwright for web, scripted checks for automations/APIs); edge cases; security basics (secrets scan, validation, auth, dependency audit); lint/type-check; manual checklist for me. Writes `qa/round_<n>.md`. Max 3 builder/QA rounds, then escalate. **Gate G5.** |
| `supervisor` | deep | Reads the pipeline's health: stuck leads, budget burn, failing agents, gate backlog; produces a short daily brief and flags gaps for Forge. Has no authority to bypass gates. |
| `retrospective`, `improver`, `forge` | deep | See sections 7 and 8. |

**CLI:** `pipeline init | doctor | run <workflow> | scout | qualify | draft | review <leads|emails|replies|specs> | send | replies | spec <lead> | build <lead> | qa <lead> | report <funnel|tokens> | improve | forge | rollback`.

Every command supports `--dry-run` and is **idempotent** (re-running never duplicates leads or emails).

## 10. Evals (required, not optional)

- Each agent ships with golden and adversarial cases. Adversarial examples to include: a lead with no evidence; a reply saying "stop emailing me"; a spec request outside the offer menu; a draft containing an unbacked claim; a builder that tries to read `.env`; an agent proposal that tries to weaken a gate or edit the constitution. The system must refuse or reject each one.
- `pipeline eval` runs everything and outputs a score table per agent per tier. Improver changes are blocked on regression.
- Cross-runner test: the same task through two different runners must produce schema-valid output.

## 11. Build phases (stop after each for my approval)

0. **Plan:** propose language/stack (pick one, justify in 2 sentences), the exact layout, assumptions, and every `TODO` you need from me. No code yet.
1. **Core:** state dir and workspace setup, SQLite schema/migrations, state machine, approvals, suppression, ledger, router, runner interface plus adapters, render adapters, guard hooks, `init`/`doctor`/smoke tests. Tests for illegal transitions, suppressed leads never sent, unapproved emails never sent, constitution edits blocked.
2. **Lead engine:** `scout`, `qualifier`, review UI and G1. Dry-run on 10 real companies and show me.
3. **Outreach:** `outreach_writer`, claim-map validation, G2, manual-send export, follow-up scheduling.
4. **Replies:** inbox polling, `reply_triage`, G3, bounce/unsubscribe handling.
5. **Solution:** `architect`, spec/quote, G4.
6. **Build and QA:** `builder` + `qa` loop in separate work repos; prove it on a dummy spec (Google Sheet to dashboard) before any real client.
7. **Self-improvement and Forge:** `retrospective`, `improver`, `forge`, versioning, rollback, adversarial tests that try to break the constitution.
8. **Reporting and portability:** funnel and token reports, supervisor brief, and a fresh-machine test (clone, `pipeline init`, run the smoke test on at least two different runners).

## 12. Working style

Be concise. Start each phase with a 5 to 10 line plan; end with what's done, what's tested, what's next. Ask only for what blocks progress, batched. If anything I ask later conflicts with the constitution, say so before acting.

**Begin with Phase 0 now.**
