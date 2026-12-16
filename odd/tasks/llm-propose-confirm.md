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
| E1 | S1, S2, S3 | inline | done (15 tests RED→GREEN; full suite green with E2) | `02f48dd` |
| E2 | S1, S4, S5 (API), S6, S7 | inline | done (24 tests RED→GREEN; 541 pass on this branch) | `5611d70` |
| E3 | S5 (UI) | inline (E2 finished first, so no parallel writer reason) | done (tsc, lint, build) | see git log |

## Log

- L1 (2026-12-15) user: "Sigue con la Fase E" — continue with Phase E of the approved SARI v2 plan (`Phase E — LLM out of the control path`).
- L2 mapping: physical actions reachable from language today:
  - REST chat fast-rails (`routers/chat.py` ~:204-250), with no PIN;
  - NeMo actions `execute_*` (chat.py :33-52), driven by the LLM;
  - MCP tools (`sari_mcp_server.py`) when `SARI_MCP_HARDWARE_ENABLED=true`.

  Telegram free text and commands already require the PIN in the message and do not involve the LLM, so they stay direct.
- L3 (2026-12-15) owner: "Termina la Fase E". E2 is done, test-first: 22 of 24 new tests in `tests/unit/test_proposal_channels.py` were RED before the change.
  - Chat: the fast-rails and the NeMo actions only propose. The reply carries `proposal` (`ChatMessageResponse.proposal`, a response-only field) and says "Acción propuesta (no ejecutada)". The NeMo proposal is passed back through the `last_proposal` contextvar.
  - `actions.co`: the flows answer with `$res` (the action's own text) instead of canned success claims (S6).
  - MCP: the tools propose and never execute (S7). Telegram gets a message with ✅ Confirmar (PIN) and ❌ Rechazar buttons.
  - Telegram: `/confirmar <ID> <PIN>` checks permission first, then the PIN (counted per chat; a wrong PIN is audited); `/rechazar <ID>` takes no PIN; the help text lists both (S4).
  - `ProposalService.propose` now audits a denied proposal. The chat previously audited denials through the choke point, so parity is kept.
  - Pinned old tests updated on purpose: `test_physical_actions` (the LLM and MCP no longer execute; a human confirm does, and MCP cannot confirm its own proposal) and `test_audit` (a successful chat request leaves no audit row until it is confirmed).
- L4 E3: `components/ProposalCard.tsx` is presentational; `ChatPanel.tsx` is the container that owns the API calls and `requestPin`.
  - A chat reply with `proposal` shows the card: ID, an expiry countdown (a hint only; the server decides), "Confirmar con PIN" and "Rechazar".
  - Users without hardware permission see a note instead of the buttons.
  - A wrong or locked-out PIN (401/429) keeps the card open. Other errors close it with the server's message.
  - Checks: `npx tsc -b` clean, no lint findings in the changed files (the remaining warnings were already there), `npm run build` ok.
  - Not verified in a browser: running the stack needs `docker compose up`, which this session must not run.
- L5 Verification of E1–E3, run as a workflow with two independent verifiers (authorization/lifecycle and contract/differential).
  - No blockers. S1–S7 PASS.
  - Proved:
    - races leave exactly one winner;
    - permission is checked before the PIN on REST and Telegram;
    - the action runs as the confirming human;
    - Colang `"$res"` is rendered with Jinja and never by the LLM (nemoguardrails 0.24.1);
    - 49 differential cases are byte-identical except the requested `/start` help lines.
  - Advisories fixed test-first (13 new tests, 12 of them RED first):
    - proposal ids are 128 bit (`token_hex(16)`; the column is `String(32)`, so no migration);
    - siren durations are normalized and must be whole seconds 1..300, otherwise nothing is proposed;
    - the Telegram notice, the chat reply, the MCP reply and the UI card show the duration;
    - a store failure while deciding gives 503 on REST and a "no se ejecutó nada" reply on Telegram;
    - an account without hardware permission gets 403 for any id, so it cannot probe ids;
    - the LLM persona says actions are only proposed;
    - a proposal made before NeMo fails is still returned;
    - the UI countdown uses a local deadline, and error statuses are localized.
  - Left open:
    - rejections are recorded in `pending_actions`, not in `physical_action_log`;
    - Telegram free text "activa la sirena <PIN>" still acts directly (keyword match plus the PIN, outside S1, pre-existing);
    - proposals are response-only, so they vanish from the UI on reload while still open (`GET /api/actions/pending` is not used by the UI yet).
- L6 RDD review of `b9b5519..0c2cf44`.
  - Lineage `review-b2c10883eb612a65`, owner granted consent, four lenses.
  - Result: approved and acknowledged, with no blockers.
  - Advisories fixed test-first (3 RED tests):
    - `GET /api/actions/pending` now needs hardware permission;
    - a wrong PIN is still refused (401 / PIN reply) when the audit store is down;
    - every store failure while deciding (including the re-read after a refused decide) returns STORE_DOWN / 503, through one shared `ProposalService._claim`;
    - the router reuses the service's `DENIED` / `STORE_DOWN` results;
    - `import re` is grouped with the other imports;
    - the persona no longer hard-codes the TTL.
  - Refuted: `R3-contextvar-propagation`. The L5 contract verifier ran the real NeMo `generate_async` and saw the proposal come back.
