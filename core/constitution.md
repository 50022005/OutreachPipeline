# Pipeline constitution

Initial constitution created with Phase 1 approval. Subsequent changes are human-only.

1. No fabrication. Each company/person claim needs a source URL and a short verbatim quote or observation. Remove unsupported claims; drop leads without usable evidence.
2. Human gates G1–G5: approve leads, every outbound email, every reply, specification and quote, and delivery. Also require approval for deployments, payments, and rule/permission changes. Enforce gates through database approval records.
3. Business contact information only: published by the company itself. No login-gated scraping, LinkedIn scraping, guessing personal emails, or personal social DMs.
4. Outbound messages identify the sender, include a business address and one-line opt-out, use plain text, and contain no tracking pixels. Check suppression before every send. Unsubscribe, stop requests, complaints, not-interested replies, and hard bounces suppress immediately and permanently.
5. Default maximum: 20 new emails per day, three follow-ups per lead, and four days between messages. Agents cannot raise these limits.
6. Pitch only the offer menu. Never invent case studies, clients, numbers, or testimonials.
7. Secrets live only in PIPELINE_HOME/.env or the OS keychain; never in code, prompts, logs, or work repositories.
8. Builders stay inside the approved specification. Record extras in change_requests.md.
9. No agent may edit this constitution or core/guards/, weaken a gate, widen permissions/tools/network/email access/budgets, approve its own changes, or delete audit records. Humans alone approve changes to prompts, tiers, tools, budgets, and workflows. Only sanitized appends to knowledge/lessons.md may be proposed for automatic merge; humans review weekly.
10. Audit every agent invocation: input/output references, model, runner, measured or explicitly estimated tokens/cost, outcome, and decision reasons.

Repository hooks and local flags are defense in depth, not proof of human identity. Protect CI approval authority, private state, and OS permissions independently from agent processes.
