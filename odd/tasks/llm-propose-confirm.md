# Phase E — LLM out of the physical control path (propose → confirm)

Objective: chat, LLM (NeMo) and MCP never drive hardware; they create a short-lived proposal that an authenticated human confirms with the PIN.
Branch: `feat/llm-propose-confirm` (stacked on `feat/alarm-state-machine`). Delivery: stacked PR. Runner: `.venv/bin/pytest tests/unit -q`.

## Specs

- **S1 Proposals.** From the approved plan: "The NeMo actions in `routers/chat.py` (~:33-52) and the chat fast-rails return a **proposal** instead of executing."
  - A proposal names one physical tool and its arguments, who asked and through which channel, and expires after 60 s.
  - It is executed at most once.
  - The proposer must already be allowed to run that tool, or the request is denied at once, as today.
- **S2 Storage and confirm API.** "New Postgres table `pending_actions` with id, actor, action, expiry (60 s) and nonce, plus `POST /api/actions/{id}/confirm`."
  - The id is an unguessable one-time token.
  - Confirming and rejecting are atomic: a second confirm, or a confirm after expiry, executes nothing.
- **S3 Who confirms.** "Confirmation needs the PIN, or later a passkey."
  - Only an authenticated human with hardware permission confirms, and permission is checked before the PIN.
  - Wrong PINs are audited and rate limited.
  - The action runs through the choke point as the confirming human, so the audit names who approved it.
  - Rejecting needs the permission but no PIN.
- **S4 Telegram.** "Telegram uses an inline button plus the PIN."
  - `/confirmar <id> <PIN>` and `/rechazar <id>` work from allow-listed chats.
  - Proposals that come from MCP (no human in front of them) are announced on Telegram with the confirm command.
- **S5 Chat contract.** "Extend `ChatMessageResponse` (schemas.py:48) with `proposal`. `ChatPanel.tsx` reuses its existing `requestPin` prop."
  - The chat reply says the action was only proposed.
  - The UI offers confirm (PIN) and reject.
- **S6 Truthful replies.** "The `actions.co` replies must check `$res`; today they claim success unconditionally." NeMo flows reply with the action's own result text.
- **S7 MCP.** MCP tools create proposals instead of executing. `SARI_MCP_HARDWARE_ENABLED` still gates whether MCP may propose at all.
- **Deferred to owner decision** (each needs a dependency or a model download): Cedar policies (`cedarpy`), `qwen3:8b` benchmark/switch, Llama Prompt Guard 2 (gated licence), NeMo Guardrails upgrade.

## Tasks

| ID | Specs | Route | Status | Commit |
|---|---|---|---|---|
| E1 | S1, S2, S3 | inline | done (15 tests RED→GREEN; full suite pending) | see git log |
| E2 | S1, S4, S5 (API), S6, S7 | inline | pending | |
| E3 | S5 (UI) | writer (parallel with E2) | pending | |

## Log

- L1 (2026-12-15) user: "Sigue con la Fase E" — continue with Phase E of the approved SARI v2 plan (`Phase E — LLM out of the control path`).
- L2 mapping: physical actions reachable from language today:
  - REST chat fast-rails (`routers/chat.py` ~:204-250), with no PIN;
  - NeMo actions `execute_*` (chat.py :33-52), driven by the LLM;
  - MCP tools (`sari_mcp_server.py`) when `SARI_MCP_HARDWARE_ENABLED=true`.

  Telegram free text and commands already require the PIN in the message and do not involve the LLM, so they stay direct.
