# Inbox ingestion, replies, and G3 review

Phase 4 imports RFC822 messages, correlates known contacted leads, applies conservative safety triage, drafts responses, and requires human G3 before manual export. Sending remains manual. The Reply Triage model agent remains proposed; deterministic classification/templates work without an LLM.

## Upgrade and import

```text
pipeline init
pipeline replies --import <private-message.eml> --dry-run
pipeline replies --import <private-message.eml>
pipeline replies --maildir <private-maildir> --limit 20
pipeline replies
pipeline review replies
```

Initialization applies schema v4 and copies private inbox.yaml defaults without overwriting existing configuration. Selected .eml files may be imported individually (up to 50 per command); Maildir reads cur/new without renaming files or changing flags. Every raw message is limited to 2 MB, MIME to 100 parts, and extracted text to 100,000 characters. Attachments/embedded forwarded messages are not extracted into current reply text, and remote HTML resources are never fetched. Quoted lines, common reply separators, signatures, and HTML quote containers are excluded from classification text. Captured business text and headers remain in private state, not the engine repository.

Maildir keeps a metadata cache of immutable spool filenames, modification times, and sizes so subsequent bounded imports advance past processed files. Renamed/changed files are deduplicated by Message-ID and normalized content. Oversized messages are recorded for manual inspection without reading their body and do not starve later entries. Explicit single-file import can be used when a spool entry was modified outside normal Maildir conventions.

## Correlation and safety

Normal replies require one unambiguous sender matching an existing publicly sourced contact and at least one confirmed outgoing message. Recorded outbound Message-IDs verify thread references when available. Otherwise a unique contacted sender can be linked, explicitly marked as an unverified-thread fallback. Unknown, ambiguous, mismatched, or reported-authentication-failure senders are quarantined; no new lead/address is inferred from message bodies. Review shows quarantine and oversized-message records for operator inspection. No command automatically promotes an unknown address into an approved contact.

When confirming manual delivery, record the actual Message-ID from the sent message's headers if available:

```text
pipeline send --confirm-sent <email-id> --note "I sent the reviewed message" --message-id "<actual-id@mail-provider.example>"
```

Use the provider's actual header, not the internal pipeline email ID. If it is unavailable, omit the flag; the unique published-sender fallback remains conservative. Already-confirmed historical sends are not silently assigned invented IDs.

Current-text stop requests, explicit declines, complaints, and structured permanent delivery failures suppress immediately and permanently. They revoke pending exports and stop sequences, without sending an acknowledgement. A known published address can opt out even when multiple leads share it or a Message-ID collision prevents normal thread association. Unknown delivery-report recipients are never added to suppression. Structured multi-recipient reports only suppress known permanently failed/complaining recipients.

Temporary delivery failures pause sequences for review. Out-of-office, automatic acknowledgements, and bulk/list messages do not count as real replies, advance the conversation funnel, or trigger a response. Explicit new-text opt-outs take priority over automatic headers. Operational bounce/auto types require matching message/report evidence; human/model triage cannot invent them or downgrade a deterministic stop decision.

Message-ID plus normalized-content checks prevent duplicate reply/draft records. Transport-only header changes do not change the content hash. Reusing an ID for different semantic content is quarantined and preserves the first captured message; safety opt-outs are still honored. Ambiguous ordinary messages stay unclassified and pause follow-ups until triaged.

## Human triage and response drafts

```text
pipeline replies --reply-id <id>
pipeline replies --classify interested --reply-id <id> --note "Confirmed the intent from the thread"
pipeline replies --draft --reply-id <id>
pipeline review replies --reply-id <id>
pipeline review replies --email-id <id> --decision approved --note "Checked answer against the incoming message"
pipeline review replies --email-id <id> --decision rejected --note "Needs a more direct answer"
pipeline review replies --email-id <id> --edit-file <private-response.json> --note "Answered the specific scope question"
```

Supported business classes are interested, question, wrong_person, not_interested, unsubscribe, out_of_office, and spam_complaint. Additional operational results are auto_reply, hard_bounce, soft_bounce, and unknown. Model confidence below 0.6 remains unknown. Wrong-person handling can ask the original published contact for a pointer; it never emails an address merely suggested in a body.

Positive/question/wrong-person replies create unapproved responses when sender identity and current G1 are configured. Missing configuration does not undo inbox capture or suppression; the result explains the draft error and can be resumed later. Generic deterministic templates ask for discovery inputs without inventing prices, dates, implementation facts, or guarantees. A human must edit/review the actual answer for specificity before G3 approval. Optional approved-model output can include a response using the same typed contract and safeguards.

Response schemas are workflows/stella-outreach/schemas/response.json and triage.json. Response units use the same explicit observation/proposal/question/close structure as outreach; sender/address/opt-out are assembled by the engine. Declared company observations need exact public-evidence excerpts. G3 is still responsible for semantic entailment, scope, capability honesty, and facts hidden in other prose. Reply drafts are capped at 200 words including footer. Prices/guarantees cannot be invented before approved scope/quote review.

Edits require human reasons, preserve before/after history, increment revisions, and withdraw G3/export. Sent replies remain immutable. A newer non-automated incoming message makes an older response context stale and revokes its pending export. Listing never approves a response. Inbox handling does not rewind a lead already in a later project stage; late/terminal-stage funnel changes require separate human action.

## Manual response delivery

```text
pipeline send --export --email-id <response-email-id> --dry-run
pipeline send --export --email-id <response-email-id>
pipeline send --confirm-sent <response-email-id> --note "I manually replied using the reviewed copy"
```

The shared exporter requires G3 for replies and G2 for cold outreach. It rechecks source context, current G1, identity, suppression, revision, and claim map. When actual incoming Message-IDs exist, reply CSVs add in_reply_to/references columns; existing initial-only batch format remains compatible. No outbound transport is enabled. Export does not claim a send, and copied CSVs cannot be recalled after a later stop/rejection; the operator must use current review state.

## Opt-in IMAP polling

Configure private PIPELINE_HOME/config/inbox.yaml: enabled=true, TLS host/port, username, mailbox, max_messages (1–50), timeout_seconds (up to 60), and password_key. Put that key only in the private PIPELINE_HOME/.env, or provide an independently reviewed credential adapter before using another secret store. Defaults are disabled; this implementation supports TLS IMAP password/app-password login, not OAuth negotiation.

```text
pipeline replies --poll --dry-run
pipeline replies --poll --allow-external
```

A poll dry-run makes no network request and reads no credential. Actual polling needs explicit external opt-in and enabled private configuration. The trusted deterministic transport reads only its selected private credential key; no secret is passed to an agent or printed in errors. Models, ordinary doctor, imports, and evals never read that credential.

The transport verifies TLS certificates/hostname, selects the mailbox read-only, fetches sizes before bounded BODY.PEEK reads, and uses UIDVALIDITY/UID checkpoints. It never stores flags, marks read, moves, expunges, sends, or creates remote drafts. Successful messages commit independently; failure leaves the checkpoint before the failed message. A UIDVALIDITY reset safely replays into content/Message-ID dedupe. Oversized items are recorded in inbox_skipped and shown for manual inspection; malformed/unreadable items may require manual handling before polling can advance.

Implementation follows the installed Python IMAP signatures and the official [Python IMAP client documentation](https://docs.python.org/3.13/library/imaplib.html). Structured delivery-status fields follow [RFC 3464](https://www.rfc-editor.org/rfc/rfc3464); automatic-response indicators follow [RFC 3834](https://www.rfc-editor.org/rfc/rfc3834). These are bounded parser/transport implementations, not a claim of live-provider certification. Real account authentication has not been exercised during this phase.

## Model triage and verification

```text
pipeline replies --run-agent --reply-id <id> --allow-external
pipeline eval
python -m pytest
python scripts/demo_inbox.py
```

Model triage requires separate human activation, concrete verified models, approved agent/global budgets, and real per-call quota enforcement. It receives only selected-reply text and that lead's relevant context, quotes the supporting current text, and cannot approve a response or weaken safety decisions. Existing human-reviewed copy is not silently overwritten by a different model draft.

pipeline eval runs twenty deterministic contract cases, not LLM quality measurements. The synthetic demo uses no mailbox credentials or network: it simulates a sent outreach, ignores an automated absence response, drafts a question response for G3, exports approved copy, and then suppresses a stop request/revokes that export.
