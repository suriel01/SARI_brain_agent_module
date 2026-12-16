"""Propose → confirm: language-driven channels (chat, LLM, MCP) never run a physical action themselves.

They create a proposal; an authenticated human with hardware permission confirms it with the PIN
(checked by the channel, after the permission) and the action then runs through the choke point as
that human, so the audit trail names who approved it.
"""
import logging
import secrets
import time
from typing import Callable, Optional

from ..domain.actors import Actor
from ..domain.proposals import CONFIRMED, PENDING, REJECTED, Proposal, ProposalError, new_proposal
from .ports import AuditPort, BroadcastPort, ProposalRepository

logger = logging.getLogger("sari_proposals")

# Results shared by every channel (REST, Telegram, chat, MCP), so their texts cannot drift apart.
DENIED = {"status": "denied", "message": "⛔ Permission denied: hardware control not authorized."}
STORE_DOWN = {"status": "failed", "message": "Proposal store unavailable; nothing was executed."}

ID_ATTEMPTS = 5

DESCRIPTIONS = {
    "activate_siren": {"es": "activar la sirena", "en": "activate the siren"},
    "deactivate_siren": {"es": "desactivar la sirena", "en": "deactivate the siren"},
    "lock_gates": {"es": "bloquear los accesos (simulado)", "en": "lock the gates (simulated)"},
    "unlock_gates": {"es": "desbloquear los accesos (simulado)", "en": "unlock the gates (simulated)"},
}

TELEGRAM_PROPOSAL_MSG = (
    "🛡️ *Acción física propuesta* por `{requested_by}` ({origin}): {action}.\n"
    "Confirma en los próximos {ttl}s con `/confirmar {id} <PIN>` o recházala con `/rechazar {id}`."
)


def describe(tool: str, lang: str = "es") -> str:
    texts = DESCRIPTIONS.get(tool, {})
    return texts.get(lang) or texts.get("es") or tool


def describe_proposal(tool: str, args: Optional[dict], lang: str = "es") -> str:
    """The action plus the arguments the human is confirming, e.g. "activar la sirena (45 s)"."""
    text = describe(tool, lang)
    duration = (args or {}).get("duration_seconds")
    return f"{text} ({duration} s)" if duration is not None else text


def telegram_buttons(proposal_id: str) -> dict:
    """Inline keyboard of a proposal: confirming still needs the PIN as a command, rejecting does not."""
    return {"inline_keyboard": [[
        {"text": "✅ Confirmar (PIN)", "callback_data": f"prop_confirm:{proposal_id}"},
        {"text": "❌ Rechazar", "callback_data": f"prop_reject:{proposal_id}"},
    ]]}


def proposal_reply(result: dict, lang: str = "es") -> str:
    """What a language channel tells the human after proposing: never that the action already happened."""
    status = result.get("status")
    if status == "proposed":
        p = result["proposal"]
        ttl = max(0, int(round(p["expires_at"] - p["created_at"])))
        if lang == "en":
            return (f"🛡️ Action proposed (not executed): {describe_proposal(p['tool'], p['args'], 'en')}. "
                    f"Confirm it with your PIN within {ttl} s or reject it. ID `{p['id']}`.")
        return (f"🛡️ Acción propuesta (no ejecutada): {describe_proposal(p['tool'], p['args'], 'es')}. "
                f"Confírmala con tu PIN en los próximos {ttl} s o recházala. ID `{p['id']}`.")
    if status == "denied":
        return ("⛔ Action denied: hardware control not authorized." if lang == "en"
                else "⛔ Acción denegada: no tienes autorización para controlar el hardware.")
    detail = result.get("message", "")
    return (f"⚠️ The proposal was not recorded ({detail}). Nothing was executed." if lang == "en"
            else f"⚠️ No se registró la propuesta ({detail}). No se ejecutó nada.")


class ProposalService:
    def __init__(self, *, repo: ProposalRepository, physical_action: Callable[..., dict], audit: AuditPort,
                 broadcast: BroadcastPort, notify: Callable[[str], object],
                 clock: Callable[[], float] = time.time, new_id: Callable[[], str] = lambda: secrets.token_hex(16)):
        self.repo = repo
        self.physical_action = physical_action
        self.audit = audit
        self.broadcast = broadcast
        self.notify = notify
        self.clock = clock
        self.new_id = new_id

    # -- proposing -------------------------------------------------------------------------------
    def propose(self, actor: Optional[Actor], tool: str, args: Optional[dict] = None, *, origin: str) -> dict:
        """Stores a proposal; never touches the hardware. The proposer must already be allowed to run it."""
        if actor is None or not actor.may_run(tool):
            try:
                self.audit.record(actor, tool, "denied", f"proposal from {origin}: not authorized to propose")
            except Exception:  # noqa: BLE001 - the denial stands even if the audit store is down
                logger.exception("Could not audit a denied proposal")
            return dict(DENIED)
        now = self.clock()
        try:
            for _ in range(ID_ATTEMPTS):
                proposal = new_proposal(self.new_id(), tool, args or {}, origin=origin, requested_by=actor.name,
                                        now=now)
                if self.repo.add(proposal):
                    break
            else:
                return {"status": "failed", "message": "Could not store the proposal."}
        except ProposalError as exc:
            return {"status": "invalid", "message": str(exc)}
        except Exception as exc:  # noqa: BLE001 - the store is down: nothing was proposed, say so
            logger.error("Could not store a proposal: %s", exc)
            return {"status": "failed", "message": "Proposal store unavailable; nothing was proposed."}
        self._publish({"event": "action_proposed", "proposal": proposal.to_dict()})
        if origin == "mcp":
            self._notify(TELEGRAM_PROPOSAL_MSG.format(requested_by=actor.name, origin=origin, id=proposal.id,
                                                      action=describe_proposal(proposal.tool, proposal.args), ttl=int(proposal.expires_at - now)),
                         telegram_buttons(proposal.id))
        return {"status": "proposed", "proposal": proposal.to_dict()}

    # -- reading -----------------------------------------------------------------------------------
    def get(self, proposal_id: str) -> Optional[Proposal]:
        return self.repo.get(proposal_id)

    def pending(self, limit: int = 50) -> list:
        return [p.to_dict() for p in self.repo.list_open(self.clock(), limit)]

    # -- deciding ----------------------------------------------------------------------------------
    def check_permission(self, actor: Optional[Actor], proposal: Proposal) -> Optional[dict]:
        """None when ``actor`` may decide this proposal; otherwise the audited denial. Channels call this
        before checking the PIN, so an account without permission learns nothing about the PIN."""
        if actor is not None and actor.may_confirm(proposal.tool):
            return None
        try:
            self.audit.record(actor, proposal.tool, "denied", f"proposal {proposal.id}: not authorized to decide")
        except Exception:  # noqa: BLE001 - the denial stands even if the audit store is down
            logger.exception("Could not audit a denied decision")
        return dict(DENIED)

    def reject_pin(self, actor: Actor, proposal: Proposal, detail: str) -> None:
        try:
            self.audit.record(actor, proposal.tool, "denied", f"proposal {proposal.id}: {detail}")
        except Exception:  # noqa: BLE001 - the wrong PIN is refused even if the audit store is down
            logger.exception("Could not audit a refused PIN for proposal %s", proposal.id)

    def confirm(self, actor: Optional[Actor], proposal_id: str) -> dict:
        """Runs the proposed action once, as ``actor``. The caller has already checked the PIN."""
        proposal, refused = self._claim(actor, proposal_id, CONFIRMED)
        if refused:
            return refused
        try:
            result = self.physical_action(proposal.tool, proposal.args, actor=actor)
        except Exception as exc:  # noqa: BLE001 - reported, never a 500 after the proposal was consumed
            logger.exception("Confirmed proposal %s raised", proposal_id)
            result = {"status": "failed", "message": str(exc)}
        try:
            self.repo.set_result(proposal_id, str(result.get("status")), str(result.get("message", "")))
        except Exception:  # noqa: BLE001 - the choke point already audited the action itself
            logger.exception("Could not store the result of proposal %s", proposal_id)
        self._publish({"event": "action_decided", "id": proposal_id, "status": CONFIRMED,
                       "result_status": result.get("status")})
        return {"status": "confirmed", "proposal_id": proposal_id, "result": result}

    def reject(self, actor: Optional[Actor], proposal_id: str) -> dict:
        _, refused = self._claim(actor, proposal_id, REJECTED)
        if refused:
            return refused
        self._publish({"event": "action_decided", "id": proposal_id, "status": REJECTED})
        return {"status": "rejected", "proposal_id": proposal_id}

    # -- helpers -----------------------------------------------------------------------------------
    def _claim(self, actor: Optional[Actor], proposal_id: str, status: str):
        """Decides ``proposal_id`` as ``status`` for ``actor`` at most once: (proposal, None) when this call
        won it, otherwise (None, refusal). A store failure refuses with STORE_DOWN: nothing may run."""
        try:
            proposal = self.repo.get(proposal_id)
            if proposal is None:
                return None, {"status": "not_found", "message": "Unknown proposal."}
            denied = self.check_permission(actor, proposal)
            if denied:
                return None, denied
            now = self.clock()
            if self.repo.decide(proposal_id, status, actor.name, now):
                return proposal, None
            return None, self._not_open(proposal_id, now)
        except Exception:  # noqa: BLE001 - not consumed (or unknown), so nothing may run
            logger.exception("Could not decide proposal %s", proposal_id)
            return None, dict(STORE_DOWN)

    def _not_open(self, proposal_id: str, now: float) -> dict:
        current = self.repo.get(proposal_id)
        if current is not None and current.status == PENDING:
            self.repo.expire(proposal_id, now)
            return {"status": "expired", "message": "The proposal expired; nothing was done."}
        return {"status": "already_decided", "message": f"The proposal is already {current.status if current else 'gone'}."}

    def _publish(self, payload: dict) -> None:
        try:
            self.broadcast.publish(payload)
        except Exception:  # noqa: BLE001 - best effort
            logger.warning("Could not broadcast a proposal event")

    def _notify(self, text: str, reply_markup: Optional[dict] = None) -> None:
        try:
            self.notify(text, reply_markup=reply_markup)
        except Exception:  # noqa: BLE001 - Telegram is best effort
            logger.warning("Could not send a proposal notification")
