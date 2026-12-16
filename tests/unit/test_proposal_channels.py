"""Phase E2 (S1, S4, S5 API, S6, S7): chat, NeMo, MCP and Telegram go through proposals.

Language-driven channels never touch the hardware: they create a one-time proposal that a human with
hardware permission confirms with the PIN (REST or Telegram), and the action then runs as that human.
"""
import asyncio
import pathlib

import pytest

from app.domain.actors import Actor

PIN = "4321"
ALLOWED = "111"
STRANGER = "999"


@pytest.fixture
def notes(monkeypatch):
    from app.adapters import composition

    sent = []
    monkeypatch.setattr(composition.proposals, "notify", lambda text, reply_markup=None: sent.append((text, reply_markup)))
    return sent


def audit_rows():
    from app.database import SessionLocal
    from app.models import models

    db = SessionLocal()
    try:
        return [(r.actor_name, r.channel, r.action, r.result)
                for r in db.query(models.PhysicalActionLog).order_by(models.PhysicalActionLog.id)]
    finally:
        db.close()


def chat(client, headers, message, language="es"):
    res = client.post("/api/chat", json={"message": message, "pin": PIN, "language": language}, headers=headers)
    assert res.status_code == 200, res.text
    return res.json()


def open_proposals():
    from app.adapters.composition import proposals

    return proposals.pending()


# -- chat fast-rails (S1, S5) --------------------------------------------------------------------------
@pytest.mark.parametrize("message,tool", [("activa la sirena", "activate_siren"), ("desactiva la sirena", "deactivate_siren"),
                                          ("bloquear accesos", "lock_gates")])
def test_chat_rails_only_propose(client, admin_headers, siren, message, tool):
    body = chat(client, admin_headers, message)
    assert siren.calls == [] and audit_rows() == []
    assert body["proposal"]["tool"] == tool and body["proposal"]["status"] == "pending"
    assert "propuesta" in body["content"].lower() and body["proposal"]["id"] in body["content"]
    assert "He activado" not in body["content"] and "desactivada" not in body["content"]


def test_chat_proposal_confirmed_with_the_pin_runs_once_as_the_confirming_human(client, admin_headers, siren):
    pid = chat(client, admin_headers, "activa la sirena")["proposal"]["id"]
    res = client.post(f"/api/actions/{pid}/confirm", json={"pin": PIN}, headers=admin_headers)
    assert res.status_code == 200 and res.json()["result"]["status"] == "success"
    assert len(siren.calls) == 1 and audit_rows() == [("admin_u", "rest", "activate_siren", "success")]


def test_chat_proposal_reply_in_english(client, admin_headers, siren):
    body = chat(client, admin_headers, "activate siren", language="en")
    assert "proposed" in body["content"].lower() and "PIN" in body["content"]


def test_chat_without_permission_is_denied_audited_and_proposes_nothing(client, make_user, siren):
    monitor = make_user("chatter", role="monitor", can_create_chats=True)
    body = chat(client, monitor, "bloquear accesos")
    assert body["proposal"] is None and "denegad" in body["content"].lower()
    assert open_proposals() == [] and audit_rows() == [("chatter", "chat", "lock_gates", "denied")]


def test_chat_says_nothing_was_proposed_when_the_store_is_down(client, admin_headers, siren, monkeypatch):
    from app.adapters import composition

    def broken(*a, **k):
        raise RuntimeError("db down")
    monkeypatch.setattr(composition.proposals.repo, "add", broken)
    body = chat(client, admin_headers, "activa la sirena")
    assert body["proposal"] is None and siren.calls == []
    assert "no se registró" in body["content"].lower()


def test_old_chat_messages_have_no_proposal(client, admin_headers):
    body = chat(client, admin_headers, "hola, reporte de estatus")
    assert body["proposal"] is None
    chat(client, admin_headers, "activa la sirena")  # a proposal reply is not stored with its proposal either
    (thread,) = client.get("/api/chat/threads", headers=admin_headers).json()[-1:]
    msgs = client.get(f"/api/chat/threads/{thread['id']}/messages", headers=admin_headers).json()
    assert len(msgs) >= 2
    assert all(m.get("proposal") is None for m in msgs)


# -- NeMo actions (S1, S6) -----------------------------------------------------------------------------
def test_nemo_actions_propose_and_reply_with_their_own_result(siren):
    from app.routers import chat as chat_router

    async def as_admin():
        chat_router.current_actor.set(Actor("admin_u", "llm", True))
        text = await chat_router.action_activate_siren()
        return text, chat_router.last_proposal.get()

    text, proposal = asyncio.run(as_admin())
    assert siren.calls == [] and proposal["tool"] == "activate_siren" and proposal["origin"] == "llm"
    assert proposal["id"] in text and "propuesta" in text.lower()


def test_nemo_action_without_an_actor_is_denied(siren):
    from app.routers import chat as chat_router

    text = asyncio.run(chat_router.action_lock_gates())
    assert "denegad" in text.lower() and siren.calls == [] and open_proposals() == []


def test_colang_flows_reply_with_the_action_result_not_a_canned_success():
    flows = pathlib.Path("backend/app/guardrails/actions.co").read_text(encoding="utf-8")
    for claim in ("He activado", "ha sido desactivada", "han sido bloqueados con éxito"):
        assert claim not in flows
    assert flows.count("$res = execute") == 3 and flows.count('"$res"') >= 1


def test_chat_endpoint_returns_the_proposal_made_by_the_llm(client, admin_headers, siren, monkeypatch):
    from app.routers import chat as chat_router

    async def fake_generate(messages):
        return {"content": await chat_router.action_deactivate_siren()}
    monkeypatch.setattr(chat_router.rails_app, "generate_async", fake_generate)
    body = chat(client, admin_headers, "¿puedes callar eso por favor?")
    assert body["proposal"]["tool"] == "deactivate_siren" and siren.calls == []


# -- MCP (S7, S4) ----------------------------------------------------------------------------------------
def test_mcp_proposes_and_announces_on_telegram_with_buttons(monkeypatch, siren, notes):
    monkeypatch.setenv("SARI_MCP_HARDWARE_ENABLED", "true")
    from app import sari_mcp_server as mcp

    text = mcp.activate_siren(20)
    (proposal,) = open_proposals()
    assert siren.calls == [] and proposal["origin"] == "mcp" and proposal["args"] == {"duration_seconds": 20}
    assert proposal["id"] in text and "nothing was executed" in text.lower()
    msg, markup = notes[-1]
    assert f"/confirmar {proposal['id']}" in msg
    datas = [b["callback_data"] for row in markup["inline_keyboard"] for b in row]
    assert datas == [f"prop_confirm:{proposal['id']}", f"prop_reject:{proposal['id']}"]


def test_mcp_cannot_propose_unless_enabled(monkeypatch, siren, notes):
    monkeypatch.setenv("SARI_MCP_HARDWARE_ENABLED", "false")
    from app import sari_mcp_server as mcp

    assert "denied" in mcp.lock_gates().lower()
    assert open_proposals() == [] and notes == [] and siren.calls == []


# -- Telegram (S4) ----------------------------------------------------------------------------------------
def mcp_proposal(tool="activate_siren", args=None):
    from app.adapters.composition import proposals

    return proposals.propose(Actor("mcp:local", "mcp", True), tool, args or {"duration_seconds": 30},
                             origin="mcp")["proposal"]["id"]


def tg(text, chat_id=ALLOWED):
    from app.telegram import bot

    return bot.handle_telegram_command(text, chat_id)


def test_telegram_confirm_with_pin_runs_once_as_the_chat(siren, notes):
    pid = mcp_proposal()
    reply = tg(f"/confirmar {pid} {PIN}")
    assert "confirmada" in reply.lower() and len(siren.calls) == 1
    assert audit_rows() == [(f"telegram:{ALLOWED}", "telegram", "activate_siren", "success")]
    assert "ya" in tg(f"/confirmar {pid} {PIN}").lower() and len(siren.calls) == 1


def test_telegram_wrong_pin_runs_nothing_and_is_audited(siren, notes):
    pid = mcp_proposal()
    assert "pin" in tg(f"/confirmar {pid} 0000").lower()
    assert siren.calls == [] and audit_rows() == [(f"telegram:{ALLOWED}", "telegram", "activate_siren", "denied")]


@pytest.mark.parametrize("text", ["/confirmar", "/confirmar abc", "/rechazar"])
def test_telegram_usage_is_explained(siren, text):
    assert "uso" in tg(text).lower() and siren.calls == []


def test_telegram_unknown_proposal(siren):
    assert "no existe" in tg(f"/confirmar deadbeef {PIN}").lower()


def test_telegram_from_an_unlisted_chat_is_refused(siren, notes):
    pid = mcp_proposal()
    assert "no autorizado" in tg(f"/confirmar {pid} {PIN}", STRANGER).lower() and siren.calls == []


def test_telegram_reject_needs_no_pin_and_blocks_a_later_confirm(siren, notes):
    pid = mcp_proposal()
    assert "rechazada" in tg(f"/rechazar {pid}").lower()
    assert "ya" in tg(f"/confirmar {pid} {PIN}").lower() and siren.calls == []


def test_telegram_buttons_reject_at_once_and_ask_the_pin_to_confirm(siren, notes):
    from app.telegram import bot

    pid = mcp_proposal()
    assert f"/confirmar {pid} <PIN>" in bot.handle_telegram_callback(f"prop_confirm:{pid}", ALLOWED)
    assert bot.handle_telegram_callback(f"prop_reject:{pid}", STRANGER) is None
    assert "rechazada" in bot.handle_telegram_callback(f"prop_reject:{pid}", ALLOWED).lower()
    assert open_proposals() == [] and siren.calls == []


def test_telegram_help_mentions_confirm_and_reject():
    help_text = tg("/ayuda")
    assert "/confirmar" in help_text and "/rechazar" in help_text


# -- verifier advisories (Phase E) ------------------------------------------------------------------------
def test_proposal_ids_are_128_bit_tokens(siren):
    import re as _re

    pid = mcp_proposal()
    assert _re.fullmatch(r"[0-9a-f]{32}", pid)


@pytest.mark.parametrize("duration", [0, -5, 301, 10 ** 9, True, 2.5])
def test_out_of_range_siren_durations_are_never_proposed(monkeypatch, siren, notes, duration):
    monkeypatch.setenv("SARI_MCP_HARDWARE_ENABLED", "true")
    from app import sari_mcp_server as mcp

    assert "nothing" in mcp.activate_siren(duration).lower()
    assert open_proposals() == [] and notes == []


def test_spanish_duration_is_normalized_and_shown_to_the_human(monkeypatch, siren, notes):
    monkeypatch.setenv("SARI_MCP_HARDWARE_ENABLED", "true")
    from app import sari_mcp_server as mcp

    mcp.activar_sirena(45)
    (proposal,) = open_proposals()
    assert proposal["args"] == {"duration_seconds": 45}
    assert "(45 s)" in notes[-1][0]


def test_store_down_while_confirming_is_503_and_runs_nothing(client, admin_headers, siren, monkeypatch):
    from app.adapters import composition

    pid = mcp_proposal()

    def broken(*a, **k):
        raise RuntimeError("db down")
    monkeypatch.setattr(composition.proposals.repo, "decide", broken)
    res = client.post(f"/api/actions/{pid}/confirm", json={"pin": PIN}, headers=admin_headers)
    assert res.status_code == 503 and siren.calls == []
    assert "no se ejecutó nada" in tg(f"/confirmar {pid} {PIN}").lower() and siren.calls == []


def test_unprivileged_users_cannot_tell_real_proposal_ids_from_fake_ones(client, monitor_headers, siren):
    pid = mcp_proposal()
    for target in (pid, "0" * 32):
        assert client.post(f"/api/actions/{target}/confirm", json={"pin": PIN}, headers=monitor_headers).status_code == 403
        assert client.post(f"/api/actions/{target}/reject", headers=monitor_headers).status_code == 403


def test_llm_persona_says_actions_are_only_proposed():
    persona = pathlib.Path("backend/app/guardrails/config.yml").read_text(encoding="utf-8")
    assert "propuesta" in persona and "PIN" in persona
    assert "antes de ejecutar" not in persona


def test_a_proposal_is_not_lost_when_the_llm_fails_after_making_it(client, admin_headers, siren, monkeypatch):
    from app.routers import chat as chat_router

    async def fails_after_proposing(messages):
        await chat_router.action_activate_siren()
        raise RuntimeError("LLM crashed")
    monkeypatch.setattr(chat_router.rails_app, "generate_async", fails_after_proposing)
    monkeypatch.setattr(chat_router.requests, "post", lambda *a, **k: (_ for _ in ()).throw(OSError("no ollama")))
    body = chat(client, admin_headers, "¿puedes ayudarme?")
    assert body["proposal"]["tool"] == "activate_siren" and body["proposal"]["id"] in body["content"]
    assert siren.calls == []


def test_store_down_while_reading_a_proposal_is_503_and_runs_nothing(client, admin_headers, siren, monkeypatch):
    from app.adapters import composition

    pid = mcp_proposal()

    def broken(*a, **k):
        raise RuntimeError("db down")
    monkeypatch.setattr(composition.proposals.repo, "get", broken)
    assert client.post(f"/api/actions/{pid}/confirm", json={"pin": PIN}, headers=admin_headers).status_code == 503
    assert client.post(f"/api/actions/{pid}/reject", headers=admin_headers).status_code == 503
    assert "no se ejecutó nada" in tg(f"/confirmar {pid} {PIN}").lower()
    assert siren.calls == []


# -- RDD review advisories (lineage review-b2c10883eb612a65) ----------------------------------------------
def test_only_hardware_operators_can_list_open_proposals(client, admin_headers, monitor_headers, siren):
    pid = mcp_proposal()
    assert client.get("/api/actions/pending", headers=monitor_headers).status_code == 403
    assert [p["id"] for p in client.get("/api/actions/pending", headers=admin_headers).json()] == [pid]


def _audit_down(monkeypatch):
    from app.adapters import composition

    def broken(*a, **k):
        raise RuntimeError("audit store down")
    monkeypatch.setattr(composition.proposals.audit, "record", broken)


def test_wrong_pin_is_still_refused_when_the_audit_store_is_down(client, admin_headers, siren, monkeypatch):
    pid = mcp_proposal()
    _audit_down(monkeypatch)
    assert client.post(f"/api/actions/{pid}/confirm", json={"pin": "0000"}, headers=admin_headers).status_code == 401
    assert "pin" in tg(f"/confirmar {pid} 0000").lower()
    assert siren.calls == []


def test_store_down_after_a_refused_decision_is_503(client, admin_headers, siren, monkeypatch):
    from app.adapters import composition

    pid = mcp_proposal()
    repo = composition.proposals.repo
    real_get = repo.get
    calls = {"n": 0}

    def get_then_fail(proposal_id):
        calls["n"] += 1
        if calls["n"] > 1:  # the lookup works; the re-read after a refused decide fails
            raise RuntimeError("db down")
        return real_get(proposal_id)
    monkeypatch.setattr(repo, "decide", lambda *a, **k: False)
    monkeypatch.setattr(repo, "get", get_then_fail)
    assert client.post(f"/api/actions/{pid}/reject", headers=admin_headers).status_code == 503
    assert siren.calls == []
