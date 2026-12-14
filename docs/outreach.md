# Outreach drafting, review, and delivery

Phase 3 works without an LLM using deterministic templates or imported structured drafts. The local CLI has no SMTP sender. The current chat can use the [connected Gmail handoff](gmail-connector.md) after explicit approval; manual CSV export remains available. The optional writer runner is wired to the existing budgeted dispatcher but remains proposed and disabled until human activation and configuration.

## Setup

Run `pipeline init` to migrate an existing private database to the current schema (v3 outreach, v4 inbox/replies). Populate the private `PIPELINE_HOME/config/stella.yaml` with real sender, agency, contact_email, and postal_address values. Missing identity fields block drafting; the engine never invents an address. Keep outbound_mode as manual_export and external_operations_enabled as false.

Limits default to 20 new emails per UTC day, three follow-ups, and four-day spacing. Private configuration may lower the caps or increase spacing. Agents cannot raise them. No `.env` file is read by these stages.

## Draft and review

```text
pipeline draft --lead-id <id> --dry-run
pipeline draft --lead-id <id> --followups
pipeline review emails
pipeline review emails --email-id <id>
pipeline review emails --email-id <id> --decision approved --note "Checked copy against source evidence"
pipeline review emails --email-id <id> --decision rejected --note "Do not use this proposal"
```

Drafting requires a current G1-approved lead and one matched offer from the menu. The default creates an initial draft; --followups adds drafts up to the configured cap. Initial emails contain 60–110 words and follow-ups fewer than 70, including the signature, postal address, and opt-out. The final follow-up is a polite close. Nothing is approved by drafting or listing.

Every draft has a fixed non-factual subject, typed body units, and an engine-owned footer. The first initial unit is a canonical attribution containing an exact excerpt from this lead's evidence. A conditional proposal names the matched offer deliverable; a single low-commitment question offers a mockup/prototype. Additional raw body text, unmapped observations, cross-lead evidence, HTML/Markdown formatting, unsupported guarantees, and call-booking asks are rejected.

The engine generates claim_map.json for the subject, each body unit, and footer. Each observed company fact includes evidence IDs, source URLs, and original quotes. The annotations and grounding checks do not prove semantic entailment: G2 review must also check that no company assertions or unsupported promises are hidden in proposal/question/close text, that the excerpt is not misleading, and that the idea stays within the offer. Non-observation units must be proposals, questions, or a polite close, not disguised factual claims.

Artifacts live under `PIPELINE_HOME/leads/<lead_id>/outreach/<email_id>/`: email.txt, claim_map.json, and editable payload.json. The initial map is also written to `leads/<lead_id>/claim_map.json`. SQLite is authoritative; rerunning an unchanged draft recovers missing artifacts without duplicating records or overriding rejection.

## Import or edit copy

```text
pipeline draft --input <private-drafts.json>
pipeline review emails --email-id <id> --edit-file <private-payload.json> --note "Narrowed the proposed scope"
pipeline review emails --email-id <id> --edit-file <private-payload.json> --decision approved --note "Reviewed the revised copy"
```

Draft imports use `{"drafts": [...]}`; an edit file contains one draft object. JSON schemas are in workflows/stella-outreach/schemas/draft.json and drafts.json. Review output includes the full editable payload. Objects contain lead_id, kind (initial/followup), sequence (0 for initial, 1–3 for follow-up), offer_id, subject, and units. Each unit has role, text, evidence_ids, and excerpt. The observation sentence must be exactly `I noticed this on your site: "<excerpt>".`; its excerpt must occur in the referenced evidence quote. Other roles use empty evidence_ids and null excerpt. The engine appends the footer.

Replacing existing content requires a human one-line reason. The old/new payloads and reason are stored in append-only email_edits history. Revisions invalidate G2, return initial copy to the email_drafted stage, and revoke pending exports. Reapproval is explicit. Changes to identity, policy, evidence, or claim-map bindings block use of stale copy. If G1 itself becomes stale, human requalification is required; the engine does not silently reopen terminal lead decisions.

Sent copy is immutable. New material belongs in a later approved follow-up. Source/template data remain proposed until their separate agent activation review; implementation did not grant tools or budgets.

## Export and confirm manual sends

```text
pipeline send --export --dry-run
pipeline send --export
pipeline send --export --email-id <id>
pipeline send --confirm-sent <id> --note "I sent the reviewed message manually"
```

`send` defaults to CSV export and never contacts a mailbox. It writes only into private exports/, using UTF-8 CSV columns email_id, to, subject, body. CSV quoting preserves the approved body. Formula-like leading cells are rejected rather than silently changing content. A message must have a validated Phase 3 draft, current G1/G2, current identity/claim bindings, no suppression, correct workflow state, and an eligible due time.

Export reserves daily capacity transactionally across commands/processes. Confirmed initial sends plus pending reservations cannot exceed the configured cap. Reissuing an old batch reserves capacity on the current UTC day. Default export skips ineligible rows and reports reasons; an explicit selected-email request fails if that message is ineligible. Repeating default export does not duplicate pending messages. Selecting an already exported message returns its existing batch; selecting it separately can restore an unchanged missing CSV. Rejected, revised, or confirmed batch contents cannot be regenerated. A modified CSV fails its content check.

Export is not proof of sending: email status and sent_at remain unchanged. Confirmation requires a human note and a current approved export, checks suppression/approval/caps again, then records the manual send. Rejecting a G2 decision withdraws its pending reservation; a later explicit approval can create a fresh batch. CSV files already copied outside the pipeline cannot be recalled, so use current review state and never send withdrawn copies. Manual delivery itself is performed and attested by the operator.

## Follow-ups

```text
pipeline schedule --dry-run
pipeline schedule --lead-id <id>
```

Existing follow-up drafts are scheduled automatically after the previous manual send is confirmed, or when a new follow-up draft is added after a send. Only the next sequence is eligible, measured from the previous actual confirmed send time. Later follow-ups remain unscheduled. The schedule command reconciles stored dates without sending anything. Scheduling does not grant G2 approval.

All non-out-of-office replies, including unclassified replies, pause follow-ups. Suppression blocks them permanently. Export recomputes timing and order rather than trusting a stale scheduled_at value. Only approved due drafts can be exported; max three follow-ups and minimum four-day spacing remain enforced.

## Writer and verification

```text
pipeline draft --lead-id <id> --run-agent --allow-external
pipeline eval
python -m pytest
python scripts/demo_outreach.py
```

The writer command requires human activation of outreach_writer, verified concrete models, an approved per-agent budget, global token budgets, and actual external per-call quota enforcement. It stages only the selected lead's evidence and matched-offer context; model output undergoes the same validation as imported copy and cannot approve itself. A dry-run makes no model call or state/file changes.

pipeline eval now runs twenty deterministic stage-contract cases, including five writer and five reply-triage cases. It claims no LLM quality score. The demo creates a fresh temporary home with explicitly synthetic company/source/identity/approval/send fixtures, produces four drafts, exports one initial message, simulates a manual-send confirmation, and shows scheduling. It sends no real email and uses no network or model credentials. See inbox.md for the G3 reply path and optional Message-ID recording.

## Current-chat Gmail and supervisor checks

`supervise G1 <lead-id>` and `supervise G2 <email-id>` prepare read-only review cards; G3 covers captured replies, and G4/G5 cover scope and delivery. The chat supplies semantic review. None of these cards writes an approval or activates a background agent.

For user-selected approved emails, use the [Gmail connector guide](gmail-connector.md). The handoff preserves exact content, private identity, suppression, due-time rules, existing approvals, caps, and proof of actual Gmail delivery. Do not change the default local outbound configuration to enable it. Unknown connector results cannot be retried; they require reconciliation. This route uses Codex's connected Gmail tools, not SMTP or a standalone OAuth client.
