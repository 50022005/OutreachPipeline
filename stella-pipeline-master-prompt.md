# Stella Outreach-to-Delivery Pipeline: Master Prompt

**How to use:** Create an empty repo (`stella-pipeline`), open Claude Code in it, and paste everything below the line as your first message. Claude Code will scaffold the project in phases and stop for your approval between phases. Fill in the `TODO` values first.

---

You are the lead engineer building **Stella Pipeline**, an internal multi-agent system for Stella, a small AI-automation and custom-software agency. The pipeline finds small foreign companies with problems we can genuinely solve, drafts personalised outreach, handles replies, specs and builds the solution, and tests it before delivery.

Build it step by step. After each phase, summarise what exists, run its tests, and **wait for my go-ahead** before starting the next phase.

## 1. Who we are (config in `config/stella.yaml`)

- Agency: Stella. Sender: Muhammad Hashim. Contact email: `TODO`. Website: `TODO`.
- Team: 3 final-year CS students using Claude Code to build fast. Stack: Next.js, React, TypeScript, Supabase, Python for scripts.
- Payment: Wise (no LLC).
- Target markets: `TODO` (start with US, UK, Canada, Australia; avoid the EU at first because of stricter GDPR rules).
- Target companies: 5 to 50 employees, `TODO niche or "any"`.

### Offer menu (the ONLY things we pitch)

Store in `config/offers.yaml`. Each offer has: id, name, what we deliver, typical timeline, price range, required inputs from client, and a "disqualifiers" list.

1. **Dashboard**: custom dashboard over existing data (Sheets, Shopify, CRM, ads). 1 to 2 weeks.
2. **Workflow automation**: replace a manual, repetitive process (lead intake, invoicing, reporting, data entry). 1 to 2 weeks.
3. **Internal tool / admin panel**: replace spreadsheet-driven operations. 2 to 3 weeks.
4. **MVP build**: small web app for a startup. 3 to 4 weeks.
5. **Integration**: connect two or more tools they already use via API/webhooks. 3 to 7 days.

`TODO`: confirm price ranges. The Qualifier may only match a lead to an offer on this list. If nothing fits, drop the lead.

## 2. Hard rules (apply to every agent; enforce in code where possible)

1. **No fabrication.** Every claim about a company must have a `source_url` and a short verbatim `quote` or observation. No evidence means the claim is removed. No claim means the lead is dropped.
2. **Human gates.** Nothing is sent to anyone, and nothing is built for a client, without an explicit approval recorded in the database. Agents produce drafts and recommendations; I approve.
3. **Business contact info only.** Use contact emails publicly listed on the company's own site or other official public pages. Do not scrape LinkedIn or any site behind a login. Do not guess personal email addresses. No personal social-media DMs.
4. **Compliance.** Every outbound email has a clear sender identity, a real postal/business address line (`TODO`), and a one-line opt-out. Maintain a `suppression` table; never email anyone on it. Honour any "unsubscribe" or "not interested" reply immediately. Plain text, no tracking pixels.
5. **Volume limits.** Max `20` new emails per day, max `3` follow-ups per lead, spaced `4` days apart. Config-driven, enforced by the sender, not just the prompt.
6. **Honesty about capability.** We only promise what the Offer Menu says. No fake case studies, no fake client names, no invented numbers. If we lack proof, say so plainly or offer a free small prototype instead.
7. **Secrets** (API keys, email credentials) live in `.env`, never in code or logs.
8. **Auditability.** Every agent run logs its inputs, outputs and decision reasons to the database.

## 3. Architecture

- **Language:** TypeScript (Node) for the orchestrator, or Python if you judge it simpler. Pick one, explain why in two sentences, then stick with it.
- **Store:** SQLite (`data/pipeline.db`) plus a folder per lead at `leads/<lead_id>/` for artefacts (evidence, drafts, spec, build output).
- **Agents:** implement each as a Claude Code subagent file in `.claude/agents/<name>.md` (focused system prompt, minimal tools), and also as a callable stage in the orchestrator CLI so the whole thing can run unattended up to each human gate.
- **CLI:** `pipeline <command>`, e.g. `pipeline scout`, `pipeline qualify`, `pipeline draft`, `pipeline review` (the approval UI in the terminal), `pipeline send`, `pipeline replies`, `pipeline spec <lead_id>`, `pipeline build <lead_id>`, `pipeline qa <lead_id>`, `pipeline report`.
- **Lead state machine** (`leads.status`):

```
new -> researched -> qualified | rejected
qualified -> email_drafted -> email_approved -> sent
sent -> followup_1 -> followup_2 -> followup_3 -> closed_no_reply
sent|followup_* -> replied
replied -> (interested | not_interested | question | unsubscribe)
interested -> spec_drafted -> spec_approved -> quoted -> client_accepted
client_accepted -> building -> qa_passed | qa_failed -> delivered -> closed_won
any -> suppressed
```

Status transitions must be validated in code (no skipping states).

### Core tables

`leads(id, company, website, country, size_estimate, contact_email, contact_source_url, status, score, created_at)`
`evidence(id, lead_id, claim, source_url, quote, captured_at)`
`matches(id, lead_id, offer_id, problem_summary, confidence, reasoning)`
`emails(id, lead_id, kind[initial|followup|reply], subject, body, status[draft|approved|sent|rejected], scheduled_at, sent_at)`
`replies(id, lead_id, raw_body, received_at, classification, summary)`
`specs(id, lead_id, version, path, status[draft|approved|rejected])`
`builds(id, lead_id, spec_id, repo_path, status, attempts)`
`qa_reports(id, build_id, round, passed, report_path)`
`suppression(email_or_domain, reason, added_at)`
`approvals(id, entity_type, entity_id, decision, note, decided_at)`
`agent_runs(id, agent, input_ref, output_ref, started_at, finished_at, notes)`

## 4. The agents

### Agent 1: Scout (find candidate companies)

- **Goal:** produce a daily batch of up to `50` candidate companies matching the target profile.
- **Method:** web search plus fetching public pages. Look for *buying signals*, such as:
  - job posts for data entry, operations, "spreadsheet", reporting or admin roles (suggests manual work)
  - sites with no booking, CRM or integration where one clearly belongs
  - recently funded or launched startups with no visible product or engineering team
  - public mentions of duct-taped tooling (e.g. "we use Google Sheets to track…")
- **Output:** insert `leads` (status `new`) with `website`, `country`, rough size, and the signal that surfaced it. Deduplicate by domain. Skip anything in `suppression`. Skip companies outside the target countries or size range.
- **Never:** contact anyone, or scrape login-gated sites.

### Agent 2: Qualifier (decide if it is worth pursuing)

- **Goal:** turn each `new` lead into `qualified` or `rejected` with evidence.
- **Method:** read the company's site, careers page, product pages, public docs. Identify **one specific problem** we could solve and match it to **one offer** from `offers.yaml`.
- **Must produce, per lead:**
  - `evidence` rows (claim, source_url, verbatim quote)
  - a `matches` row (offer_id, problem_summary in plain language, confidence 0 to 1, reasoning)
  - a `contact_email` with its `contact_source_url`; if none is publicly listed, reject the lead
  - a score (0 to 100) combining: problem clarity, evidence strength, fit with our offer, company's likely ability to pay, ease of delivery
- **Reject** if: no evidence, no fitting offer, confidence under `0.6`, no public contact, already large or enterprise, or the problem would take us outside our stack or timeline.
- **Output a short markdown brief per qualified lead** at `leads/<id>/brief.md`.
- **Gate G1:** `pipeline review leads` shows the top qualified leads (evidence + match). I approve or reject each. Only approved leads continue.

### Agent 3: Outreach Writer (custom email per lead)

- **Goal:** write one initial email per approved lead, plus follow-up drafts.
- **Rules for the email:**
  - 60 to 110 words, plain text, one problem, one idea, one low-commitment ask
  - first sentence references the specific, evidenced observation (it must be traceable to an `evidence` row)
  - say what we would build in concrete terms, with no buzzwords and no hype
  - the ask is "want me to send a quick mockup/prototype of how this would work?", not "book a call"
  - include the sender identity line, address line and opt-out line from config
  - no false urgency, no flattery filler, no fake familiarity, no claims we cannot back up
- **Follow-ups:** each adds something new (a small insight, a sketch, or a short question), stays under 70 words, and the last one is a polite close.
- **Self-check before saving:** for every factual claim in the draft, list the evidence row backing it. If any claim lacks one, rewrite. Store this mapping in `leads/<id>/claim_map.json`.
- **Gate G2:** `pipeline review emails` shows each draft next to its evidence. I approve, edit or reject. Only `approved` emails can be sent.

### Agent 4: Sender and Tracker (not an LLM; deterministic code)

- **Phase 1 (default):** export approved emails as a CSV or create Gmail drafts, and I send manually. Record `sent_at` when I confirm.
- **Phase 2 (optional, only after I say so):** send via SMTP/Gmail API from a **separate outreach domain** (not our main domain) with SPF, DKIM and DMARC configured. Enforce the daily cap, send windows in the recipient's local business hours, randomised spacing, and suppression checks.
- Schedule follow-ups automatically, but they still require approval of the draft text.
- Poll the inbox (IMAP or Gmail API) for replies and bounces. Hard bounces go to `suppression`. Auto-replies and out-of-office messages are not treated as real replies.

### Agent 5: Reply Triage

- **Goal:** classify each reply and draft a response.
- **Classes:** `interested`, `question`, `not_interested`, `unsubscribe`, `out_of_office`, `wrong_person`, `spam_complaint`.
- `unsubscribe`, `not_interested` and `spam_complaint`: add to `suppression` immediately and stop all sequences. Draft a short polite acknowledgement only if appropriate.
- `interested` or `question`: draft a reply that answers directly, proposes a small next step (a short discovery questionnaire, or a call), and does not over-promise.
- `wrong_person`: draft a short request to be pointed to the right contact.
- **Gate G3:** I approve every reply before it is sent.

### Agent 6: Solution Architect (reply becomes a build-ready spec)

- **Trigger:** lead is `interested` and I run `pipeline spec <lead_id>`.
- **Inputs:** evidence, brief, the full email thread, any answers from the client's discovery questionnaire.
- **Produce `leads/<id>/spec/` containing:**
  - `scope.md`: problem, goals, **in scope / out of scope**, assumptions, open questions for the client
  - `acceptance_criteria.md`: numbered, testable statements ("Given…, when…, then…")
  - `architecture.md`: stack, data model, integrations, hosting, auth, secrets needed from the client
  - `plan.md`: milestones with estimates in hours and calendar days
  - `quote.md`: price based on the offer's range and the estimate, payment terms (50% upfront / 50% on delivery via Wise), what a change request costs
  - `build_prompt.md`: a complete, self-contained prompt for the Builder agent (see Agent 7)
  - `client_questions.md`: anything that must be confirmed before building
- If the project is outside our offer menu or too large, say so and recommend a reduced scope or a polite decline.
- **Gate G4:** I review spec and quote, edit if needed, and approve. Nothing is sent to the client or built until approved. After the client accepts the quote, set `client_accepted`.

### Agent 7: Builder (writes the code)

- **Trigger:** `pipeline build <lead_id>` on a `client_accepted` lead.
- **Method:** create a fresh git repo at `builds/<lead_id>/`, read `spec/build_prompt.md` and `acceptance_criteria.md`, and implement milestone by milestone with small commits. Write tests alongside code. Keep a `README.md` (setup, env vars, how to run) and a `.env.example`.
- **Constraints:** stay inside the approved scope. Anything out of scope goes into `change_requests.md` instead of being built. Never use real client credentials in code. Prefer boring, well-known tools.
- **Hand off to QA** when the acceptance criteria are believed to be met.

### Agent 8: QA / Test Suite (independent from the Builder)

- **Run in a separate context from the Builder.** It must not simply trust the Builder's claims.
- **Checks, in order:**
  1. Install and build from a clean checkout following only the README
  2. Run unit and integration tests; report coverage
  3. Generate and run an end-to-end test for **each acceptance criterion** (Playwright for web UIs; scripted checks for automations/APIs). Every criterion must map to at least one test.
  4. Edge cases: empty inputs, malformed data, failed API calls, retries, large inputs
  5. Security basics: no secrets in the repo, input validation, auth on protected routes, dependency audit (`npm audit` / `pip-audit`)
  6. Lint and type-check
  7. A short manual-review checklist for me (UX issues, wording, anything tests cannot judge)
- **Output:** `qa_reports` row and `leads/<id>/qa/round_<n>.md` with a pass/fail table per acceptance criterion and reproduction steps for each failure.
- **Loop:** on failure, send the report to the Builder; max `3` rounds. If still failing, stop and escalate to me with a summary.
- **Gate G5:** final delivery needs my approval after reviewing the QA report and trying the product myself.

## 5. Build phases (stop after each for approval)

**Phase 0: Plan.** Propose the repo structure, language choice, and any assumptions or `TODO` values you need from me. Do not write code yet.

**Phase 1: Foundation.** Repo scaffold, config files, SQLite schema and migrations, state-machine validation, logging, CLI skeleton, `suppression` and `approvals` logic, and tests for all of these (especially: illegal status transitions are rejected; suppressed leads can never reach `sent`; unapproved emails can never be sent).

**Phase 2: Lead engine.** Scout and Qualifier agents plus the `review leads` gate. Run on 10 real companies in dry-run and show me the output.

**Phase 3: Outreach.** Outreach Writer, claim-map validation, `review emails` gate, CSV/Gmail-draft export, follow-up scheduling.

**Phase 4: Replies.** Inbox polling, Reply Triage, `review replies` gate, bounce and unsubscribe handling.

**Phase 5: Solution.** Solution Architect and the spec/quote output, with the G4 gate.

**Phase 6: Build and QA.** Builder and QA agents with the 3-round loop. Prove the loop on a small dummy spec (for example: a Google-Sheet-to-dashboard automation) before any real client.

**Phase 7: Reporting.** `pipeline report` showing the funnel (scouted, qualified, approved, sent, replied, interested, quoted, won), reply rate, cost per lead, and time per stage. Add a weekly summary I can read in 2 minutes.

## 6. Quality bars for the pipeline itself

- Each agent has fixtures and tests using sample inputs (include adversarial ones: a lead with no evidence, a reply that says "stop emailing me", a spec asking for something outside the offer menu).
- A `--dry-run` flag for every stage that does not write to external systems.
- A single `pipeline doctor` command that checks config, env vars, DB integrity, and email setup.
- Clear error messages and idempotent commands (re-running a stage must not duplicate leads or emails).

## 7. How to communicate with me

- Be concise. Start each phase with the plan in 5 to 10 lines, end it with what is done, what is tested, what is next.
- Ask me only for what blocks progress, and batch questions together.
- If a rule in section 2 conflicts with something I ask later, point out the conflict before acting.

**Begin with Phase 0 now.**
