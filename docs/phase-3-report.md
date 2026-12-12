# Phase 3 implementation report

2026-12-10. Continued with the user's instruction to build the next phase.

## Delivered

- Schema v3 adds draft contracts/claim maps, append-only before/after edit history, export batches, and per-message revision reservations. Earlier lead/configuration data are preserved.
- Deterministic initial/follow-up templates and typed draft imports require current G1 and one matched offer. Bodies include a machine-assembled sender identity, business-address line, and opt-out. Initial length is 60–110 words; follow-ups remain below 70 words, including footer.
- Factual observation units require exact source excerpts and this lead's evidence IDs. Raw unannotated body fields, foreign/missing evidence, invented excerpts, unsupported subjects, formatting, guarantees, and call-booking asks are rejected. The engine generates per-email and initial lead-level claim maps.
- G2 review lists copy, editable payload, source quotes, claim maps, validation errors, and approval state. Human edits require one-line reasons, preserve before/after, increment revisions, withdraw approval/pending export, and return initial copy to review. Rejections are preserved on rerun; sent copy is immutable.
- Manual CSV export checks current G1/G2, metadata/content integrity, identity, suppression, stage, due time, and limits. It reserves daily capacity transactionally, including concurrent commands; reissuing old batches reserves current-day capacity. Exporting never marks a message sent.
- Manual confirmation requires a human note and current approved export, repeats delivery checks, records the attested send, and automatically schedules the next existing follow-up from that actual confirmed send time. Replies/unclassified inbox messages pause sequences. Timing and order are recomputed before export.
- Optional Outreach Writer runner integration stages only selected-lead context and validates output through the same services. The agent remains proposed. No activation, tool/budget increase, gate removal, constitution edit, or guard edit occurred.
- Five synthetic writer contract cases extend pipeline eval to fifteen cases; a reproducible no-network demo is in scripts/demo_outreach.py.

## Validation

- **139 regression tests passed** across foundation, research, and outreach.
- **15/15 deterministic contract eval cases passed**; no model quality score is claimed.
- Generated-instruction synchronization and approved-permission baseline checks passed.
- The synthetic end-to-end demo generated four drafts, simulated G1/G2 review, exported one initial message, simulated manual confirmation, and scheduled the first follow-up. No real email, network request, or paid model call occurred.
- Package v0.3.0 includes the new engine modules, neutral contracts, workflow schemas, and eval fixtures. Isolated installation verification checks its CLI, bundled evals, initialization/migration, and generated instructions outside the source checkout.

## Remaining setup and boundaries

Actual sender contact/address, concrete model mappings, authentication, approved per-agent/global budgets, and externally enforced per-call quotas remain unconfigured. The deterministic stages work with operator-supplied reviewed data, but live agents still require separate human activation and configuration. No real G1-approved lead was drafted or contacted during this phase.

Grounding checks verify declared observations and structural coverage; G2 remains responsible for semantic entailment, misleading excerpts, disguised factual assertions in other units, and scope/capability honesty. This foundation does not claim automatic factual understanding of arbitrary prose.

CSV export is the approved manual-send path, not an email transport. Already copied artifacts cannot be recalled; the operator must honor current review/suppression state and attest actual manual delivery. Mailbox draft creation, SMTP/Gmail delivery, inbox polling, and reply handling are not enabled by this phase.

Phase 4 (inbox ingestion, Reply Triage, G3, bounces/unsubscribes) has not started and requires the phase-boundary approval in both master prompts.
