# Open the folder and ask the chat

The default interface is the assistant chat already open in this repository. Say “do outreach for small accounting firms”, “find leads for this offer”, “handle these replies”, or “continue where we stopped”. The assistant uses the engine as private memory and guardrails, and supplies the reasoning through the current conversation. You do not need a second Codex CLI, another model subscription, API keys, or standalone-runner configuration for this path.

## Starting a fresh chat

Open this same folder in a new Codex chat and say **“Do outreach.”** No history from the implementation chat is required. The repository instructions tell the new assistant to run `python -m core assist`, which returns saved target settings, pending packet IDs, and current next actions. It resumes from private state rather than restarting development or asking for information already saved.

Use the same PIPELINE_HOME (the default is ~/.pipeline on the same machine). If you intentionally use a custom private home/workspace, keep those environment settings consistent across chats. The assistant saves agreed non-secret business settings in private configuration and submits completed stage data through the engine, so they survive the conversation. Conversation text alone is not durable pipeline state or an approval record. Reopening a chat does not reset valid approvals, waive missing gates, or make stale pending tasks valid.

Codex discovers repository guidance through [AGENTS.md project instructions](https://learn.chatgpt.com/docs/agent-configuration/agents-md). The generated guidance includes the neutral workflow in workflows/stella-outreach/CHAT.md. Start a new chat in the folder after updating the repository so the instructions are loaded. Other coding assistants can follow their generated CLAUDE.md/GEMINI.md equivalents.

## First use

Python 3.11+ and the declared Python dependencies are required for local validators/state. Git is needed later for project builds and improvement branches. The assistant can handle ordinary installation and initialization within the host's permissions:

```text
python -m pip install -e .
python -m core assist
python -m core init
python -m core assist
```

Initialization explicitly creates PIPELINE_HOME (default ~/.pipeline) and PIPELINE_WORKSPACE (normally ~/work), outside this public engine repository. If the engine itself was cloned inside ~/work, the unconfigured project default safely becomes ~/pipeline-projects; explicitly configured overlapping paths are still rejected. Actual contacts, reports, task packets, drafts, and sender settings stay private. The assistant never needs to read `.env` to operate this chat path.

The assistant asks for what blocks the next step. Usually it needs a target niche before initial research; target countries and size already have defaults. Sender contact/address are needed before drafting/export, and pricing/capacity/client answers before quotes. Do not paste live credentials into the chat or commit them. A mailbox connection is optional; selected `.eml` files work for replies.

## Scoped tasks and saved state

The user does not have to memorize these commands. The assistant runs them as implementation details:

```text
python -m core assist
python -m core assist --stage scout
python -m core assist --stage qualify --lead-id <id>
python -m core assist --stage draft --lead-id <id>
python -m core assist --stage reply --lead-id <id> --reply-id <reply-id>
python -m core assist --stage spec --lead-id <id>
python -m core assist --stage build --lead-id <id>
python -m core assist --packet-id <id> --input <private-response.json>
```

Packets contain the applicable neutral instructions, typed output contract, and only the selected task context. Sources are untrusted data; captured excerpts can be marked truncated. The assistant must fetch/read necessary official proof rather than fill gaps by guessing. Chat-discovered Scout submissions require `--fetch` for independent engine capture/quote validation. Preparing Scout with `--operator-snapshots` is reserved for research explicitly supplied by the human; generated snapshots must never be relabeled as human-provided proof. Tests/demo use clearly synthetic supplied fixtures without network access. Applying a packet checks current context and delegates to existing validators. Wrong-lead outputs, stale sources/state, suppression, missing approvals, unsupported claims, and unaccepted builds still fail. Identical completed submissions return the stored result; a different result requires a fresh packet. No submission approves a human gate or starts a model process.

Private packet files can be restored from their database record but changed files are not overwritten. If an operation stops after writing its underlying stage but before recording its chat result, inspect current state and prepare a fresh scoped task; do not assume an external action happened. The scoped assist-packet bridge contains no send, approval, payment, or deployment task. Gmail has a separate guarded connector handoff; it never creates an approval.

The assistant should continue safe work rather than repeatedly requesting “continue”. It pauses when a real business decision is needed: G1 lead review, G2 each outreach, G3 each reply, G4 specification/quote, G5 tried-product/delivery review, or the applicable external-action gate. Approvals are tied to the selected current material, never inferred from the assistant's own conclusion. Manual exports remain files only. You can approve a clearly identified email and instruct sending in this chat. For connected Gmail, follow [the one-use connector handoff](gmail-connector.md), capture the real result, and independently verify the SENT message before recording delivery.

## Reports and background execution

`python -m core report weekly --format markdown` provides a short deterministic brief. Hosted-chat usage and cost are unknown to the local ledger; they are not shown as free, measured, or quota-enforced. Engine runner limits still apply to separately launched model processes and are never disabled to make chat mode work.

`doctor --smoke` and `report portability` concern the optional standalone-runner profile. They are not prerequisites for asking this chat to work. That profile needs verified mappings/authentication, external per-call quotas, and approved budgets. The pipeline cannot programmatically turn a CLI call into another turn of this already-open chat, and no hidden chat API is claimed. The current assistant reads a packet, reasons here, and submits typed local input.

This mode does not run unattended after the conversation stops. Host tools, network access, and application permissions still determine what the assistant can actually do. A cloned folder does not grant mailbox access or authorize client contact. The engine's proposed agents remain unactivated; the chat follows the human-operated manual-input workflow rather than bypassing their dispatch controls.

Chat-authored builds are recorded as current_chat/unreported model identity, not human-authored code or an audited standalone runner. Clean-checkout scripted QA and human product review remain available; they do not prove a different LLM reviewed the code. An optional model reviewer cannot attest different-model independence when the hosted Builder model identity is unknown. No hidden model identity or cross-model result is invented.

## Supervisor and connected Gmail

Use `python -m core supervise <G1|G2|G3|G4|G5> <selected-id>` for the read-only supervisor card before asking for a decision. The current chat supplies semantic review and explains remaining human checks. It cannot approve for the user. A specific approval-and-send instruction can be made in one chat response after the messages and recipients have been shown.

Follow [the Gmail connector guide](gmail-connector.md) when Gmail tools are connected. No SMTP or separate Gmail credentials are configured by the engine. `assist` includes pending Gmail attempts and provider message IDs so a new chat can reconcile a stopped/uncertain call instead of sending it again. The CLI retains disabled local outbound defaults; all actual Gmail calls belong to the current host chat and its explicit selected-message authorization.
