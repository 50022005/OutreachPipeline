# Phase 4 implementation report

Completed implementation on 2026-12-11 following the user's instruction to continue. The final regression run resumed after the automatic approval service's temporary usage limit cleared.

## Delivered

- Schema v4 adds captured inbox messages, response-to-incoming-message bindings, actual outbound Message-ID receipts, IMAP UID checkpoints, skipped-message records, and immutable-Maildir source caching. Existing lead/configuration data are preserved.
- Bounded RFC822/MIME parsing and selected `.eml`/Maildir imports. Current-text extraction ignores common quoted-thread containers, signatures, attachments, and embedded forwarded messages. Returned-message attachments cannot inject unrelated delivery-status events.
- Conservative correlation through recorded outgoing Message-IDs and publicly sourced senders; unique contacted-sender fallback is labeled explicitly. Unknown, ambiguous, or reported-authentication-failure senders are quarantined. No contact address is inferred from message bodies.
- Deterministic classification and immediate permanent suppression for explicit stop/decline/complaint/permanent-bounce events. Pending exports are revoked. Structured multi-recipient safety handling only targets known contacted addresses. Quoted opt-out text is not treated as a fresh request; explicit new-text requests override automatic-response headers.
- Automatic acknowledgements and out-of-office notices do not advance the real-reply funnel or trigger responses. Temporary failures and ambiguous real replies pause follow-ups. Message-ID/content dedupe preserves original captures; conflicting content is quarantined while known opt-outs still apply.
- Typed response drafts, G3 review/edit controls, append-only human edit reasons, current-source binding, and threaded manual CSV export. A newer real incoming message invalidates prior response approval and revokes its pending export. Sent replies are immutable. No SMTP/Gmail send transport was added.
- Opt-in TLS IMAP polling selects read-only, uses bounded size checks/BODY.PEEK reads, and checkpoints UIDVALIDITY/UID after committed messages. Dry-run does not connect or read credentials. Maildir import advances past processed/oversized entries without renaming or changing mailbox files.
- Optional Reply Triage model integration validates an exact supporting quote and optional typed response. Low confidence stays pending, and deterministic safety/operational evidence cannot be weakened. The agent remains proposed; no tools, budgets, gates, constitution, or guard code were changed.
- Five synthetic triage eval cases extend the total to twenty. scripts/demo_inbox.py demonstrates the flow without mailbox/model access.

## Validation

- **188 regression tests passed**, including 49 inbox-focused cases plus all prior foundation/research/outreach checks.
- **20/20 deterministic contract eval cases passed**; no LLM quality score is claimed.
- Generated-instruction synchronization and approved-permission baseline checks passed.
- The synthetic demo ignored an out-of-office response, drafted a business-question response without G3, simulated human G3 approval and CSV export, then honored a stop request and revoked that export. No real message was sent, and no mailbox/network/model connection occurred.
- IMAP tests used a fake server to check certificate-verifying TLS configuration, read-only selection, BODY.PEEK use, UID pagination/reset, failure checkpoint recovery, oversized handling, and sanitized authentication errors. Installed Python signatures were inspected; no real provider login was attempted.
- The v0.4.0 wheel built and installed successfully in a fresh temporary virtual environment. Outside the source checkout, its CLI passed all twenty evals, initialized schema v4, loaded bundled inbox/response contracts, verified generated instructions, and completed inbox polling dry-run without reading credentials or making network requests.

## Remaining setup and boundaries

Live polling remains disabled until private mailbox settings and credentials are supplied and explicit external opt-in is used. The transport supports TLS password/app-password login; OAuth/provider-specific authentication and real-account acceptance have not been exercised. Ordinary doctor/import/eval/model input paths do not read the mailbox credential.

All model agents still require separate human activation, concrete verified model mappings, authentication, approved budgets, and actual per-call quota enforcement. No real mailbox or lead correspondence was accessed during implementation.

Grounding checks validate declared observations and structural coverage. Human G3 review remains responsible for semantic entailment, misleading excerpts, disguised assertions, directness of answers, scope, and capability honesty. Generic deterministic response templates must be reviewed/edited for the actual question.

Quarantined or malformed messages may need operator inspection; unknown senders are never automatically promoted to contacts. Copied CSV files cannot be recalled, so manual delivery must use current approval/suppression state. Inbox handling preserves later project stages and does not silently reopen terminal funnel decisions.

Phase 5 (Solution Architect, specification/quote artifacts, and G4) has not started and requires the phase-boundary approval described in both master prompts.
