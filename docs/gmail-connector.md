# Send through Codex's connected Gmail

Use the Gmail tools available in the current Codex chat. There is no SMTP transport, app password, standalone Gmail OAuth client, or background mail service in this engine. A clone does not inherit another person's Gmail connection. The assistant discovers the current host's connector tools; their internal tool names can differ across hosts.

Say: **“Find leads, show me the supervisor review, and send the emails through my connected Gmail after I approve them.”** You can approve a clearly identified set of already-shown emails in one chat response. Each message still receives its own G2 record, and each reply its own G3 record. General instructions to do outreach do not approve future content or recipients. Lead evidence still needs G1. No new mailbox credentials go into this repository or into prompts.

## Supervisor review

`python -m core supervise G1 <lead-id>` prepares a read-only lead review. Use G2/G3 with an email ID, G4 with a spec ID, or G5 with a build ID. The current chat acts as supervisor, reads that selected material, checks factual meaning and offer fit, and explains any issues. The card includes deterministic validation errors, the evidence or claim map, remaining human checks, and current recorded approval.

The supervisor never writes approvals, changes budgets, activates agents, or calls a second model. It can recommend that material is ready for review. You make the final G1–G5 decisions in chat; the constitution and all existing gates remain unchanged. It does not claim independent-model QA or replace your product trial.

## Connector handoff

The user does not need to type the commands below. The assistant performs them for the selected, human-approved emails:

1. Run `python -m core init` to migrate private state to schema 9. Use Gmail `get_profile` to obtain the actual connected account. Its email must match the approved sender `contact_email`. Aliases are not guessed.
2. Recheck the selected email's supervisor card and current G1/G2 or G3. Obtain an explicit instruction to send this exact reviewed content to the displayed recipient. Record only the decisions the user actually made using the normal review commands.
3. Run `python -m core gmail prepare --email-id <id> --account <profile-email>`. This validates the stored draft, evidence, identity, suppression, approvals, due time and limits. It uses the existing private export reservation mechanism to reserve daily capacity. The CSV is an internal reservation/fallback artifact; the user does not need to copy it into Gmail.
4. Immediately before the connector call, run `python -m core gmail begin --send-id <id> --account <profile-email> --allow-external`. This rechecks approval/content/suppression and claims a one-use attempt. Use the returned exact `arguments` with the connected Gmail `send_email` tool **once**, immediately and within its five-minute handoff window. Do not add recipients, attachments, HTML, quoting, tracking, or change any text. Do not use SMTP or an unrelated executable. If the tools are unavailable, stop before claiming dispatch and explain what is missing.
5. Capture the actual connector result into a selected private JSON file, then run `python -m core gmail reported --send-id <id> --input <send-result.json>`. This retains the returned Gmail message ID, but does not claim verified delivery yet.
6. Use Gmail `read_email` in full format on that exact message ID. Store the structured tool result (not the surrounding tool envelope) in private JSON. Run `python -m core gmail complete --send-id <id> --input <read-message.json>`. The engine requires SENT, matching sender/recipient, exact subject/plain-text body, and a timestamp consistent with this attempt. It stores Gmail IDs, proof and the actual send time, then advances the existing workflow without adding or inventing an approval. The RFC Message-ID is retained when Gmail provides it.

Each call sends the approved plain-text message as a standalone message. It does not request automatic reply quoting or guarantee Gmail conversation threading. This preserves the exact approved body and footer for initial emails, follow-ups and G3 responses. The user sees the recipient, subject and body before approval.

## Recovery and boundaries

If the connector times out, errors, or the chat stops after dispatch begins, **never retry the send**. Record `gmail uncertain --send-id <id>` if the chat is still running. A new chat's `assist` output includes pending Gmail attempts and any known message ID. Investigate the selected attempt using that ID or narrowly scoped Sent-mail searches and match the actual content. Record a recovered provider result and independently read proof only when you have actual Gmail evidence. An unsuccessful search is not proof that sending never happened. Otherwise leave delivery unresolved for human investigation.

Unresolved calls block sending the same email through either route and retain conservative daily capacity across date changes. `gmail status --send-id <id>` shows the retained record. Duplicate claims and duplicate receipts do not cause a second send. Prepared but unclaimed handoffs may be refreshed when content or the UTC day changes; already-claimed attempts cannot be refreshed into another send.

If Gmail really sent a message but approval, suppression, or content changed before its receipt was recorded, the engine preserves that delivery proof as a policy exception, blocks resend, and alerts the supervisor. It does not reverse suppression, invent approval, advance a conflicting workflow state, or conceal what happened. Such records require human reconciliation; operational funnel reports based on normal workflow transitions do not count them as finalized sends.

The engine is not an OS sandbox or a privileged connector proxy. It trusts the operator chat to use the exact one-use packet, honor its expiry and immediately call the connector after preflight. It cannot cryptographically authenticate JSON receipts supplied by that same operator or make a separate connector call atomic with SQLite. A mailbox connection alone does not authorize sending, and connector availability/permissions remain controlled by the host. Offline tests use synthetic tool results; they do not claim real Gmail delivery.

Keep repository outbound defaults unchanged: the local CLI still has no network sender, and optional standalone runners remain separately gated. Gmail execution happens only in the current chat with the connected tools and the selected send instruction.
