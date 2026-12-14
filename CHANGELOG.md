# Changelog

## 0.9.0 — connected Gmail and supervisor preflight

- Current-chat Gmail connector handoffs after explicit selected-message approval; no SMTP or standalone Gmail credentials.
- One-use dispatch, persisted provider IDs, independently read SENT proof, duplicate prevention, conservative unknown-delivery reservations, and policy-exception records.
- Read-only supervisor review cards for G1–G5 and pending Gmail recovery in fresh chats. Human approvals and proposed-agent permissions remain unchanged.
- Schema 9 migration retains existing state. Offline tests use synthetic connector results; they make no real-mail delivery claim.

## 0.8.1 — initial publication candidate

- Chat-first setup and resumption across fresh chats using private saved state.
- Evidence-backed lead qualification, gated outreach and reply handling, accepted specifications, isolated builds and QA, reviewed improvement proposals, and private reporting.
- Packaged neutral instructions and deterministic evaluation fixtures; offline clone/bootstrap verification.
- Release fixes for database connection closure, linked artifact paths, Windows reparse-point detection, and UTF-8 build/QA file limits before filesystem writes.

The owner approved MIT licensing, the initial commit, and private GitHub publication on 12 December 2026. Optional live provider portability and a fresh physical-machine trial remain unverified. The current-chat workflow requires neither standalone runners nor API credentials.
