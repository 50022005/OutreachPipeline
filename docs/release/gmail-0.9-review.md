# Version 0.9.0: connected Gmail and supervisor review

Requested on 14 December 2026: send approved emails through the current Codex Gmail connector, prepare supervisor checks, and update GitHub. No real email was sent during implementation or testing.

## Behavior

The chat prepares a supervisor card for the selected lead, email, response, specification or build. Deterministic checks and the selected evidence are presented alongside remaining human checks. G1–G5 approvals remain human decisions; the supervisor never writes an approval. Optional standalone agent activation, tools, budgets and permission records are unchanged.

For a selected, human-approved message, the chat obtains the actual connected Gmail account, prepares a reserved handoff, claims a one-use attempt, and invokes the existing Gmail send tool with the exact plain-text payload. The send result's provider ID is captured first. A separate full read of that exact SENT message must match the sender, recipient, subject, body, timestamps and captured thread ID before delivery is recorded. Reply-To is bound to the approved sender. No SMTP, app password, stored Gmail OAuth client, second model or background sender is added.

Existing validators and reservations protect evidence, sender identity/address/opt-out, G1/G2/G3, suppression, follow-up spacing, ordering and daily limits. An unknown call cannot be retried through either route. A real confirmed delivery that conflicts with subsequently changed policy is retained as a policy exception; no approval or suppression is overwritten. Fresh chats recover pending attempts and known Gmail IDs, and supervisor briefs flag unresolved delivery or reconciliation exceptions.

The schema-9 migration is additive. Existing private configuration is retained. Global local-outbound defaults stay disabled/manual-export; the connector is a separate host-chat handoff requiring a selected-email send instruction. The engine has no hidden API into the chat.

## Verification

- Full local run: 346 passed, 2 symlink-privilege skips (348 tests collected). Five additional cases were added after collection; focused runs of all 27 Gmail cases and all three new supervisor gate cases passed. The current combined inventory is 353 tests, with 351 passing and two skipped on this Windows account.
- The focused integration run covering Gmail, reporting/chat recovery and CLI/guards passed all 60 selected cases before the last five cases were added.
- All 55 deterministic contract evals passed, with zero model calls. Generated instructions, Ruff F checks, source/archive privacy inventory, and the permission baseline passed.
- A wheel installed outside the checkout initialized schema 9, exposed pending-Gmail recovery in chat assistance, loaded the connector guide, passed generated-file synchronization, and passed all evals using host-installed dependencies in a fresh virtual environment.
- Actual Gmail delivery remains untested. Tests use clearly synthetic provider results and captured messages; they do not attest any real send, Gmail authentication, external tool success, independent-model judgment or measured model quality.

## Boundaries

Read [the operational connector guide](../gmail-connector.md). The trusted chat performs separate tool calls; they are not atomic with SQLite and the engine cannot cryptographically authenticate operator-supplied JSON. The host must actually expose Gmail sending and reading tools. Exact-body messages are sent without requesting automatic quoting/threading. Unresolved or conflicting deliveries require human investigation rather than a potentially duplicate retry. No G1–G5 gate, constitution rule or guard implementation was weakened.
