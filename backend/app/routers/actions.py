"""Proposed physical actions over HTTP: list the open ones, confirm (PIN) or reject them."""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..adapters.composition import proposals
from ..application.proposals import DENIED, STORE_DOWN
from ..domain.actors import Actor
from ..security import require_pin
from .deps import get_current_user

router = APIRouter()

HTTP_STATUS = {"denied": 403, "not_found": 404, "expired": 410, "already_decided": 409, "failed": 503}


class ConfirmRequest(BaseModel):
    pin: Optional[str] = None


def _respond(result: dict) -> dict:
    if result.get("status") in ("confirmed", "rejected"):
        return result
    raise HTTPException(status_code=HTTP_STATUS.get(result.get("status"), 500), detail=result)


def _decider(current_user: dict, proposal_id: str):
    actor = Actor.from_user(current_user, "rest")
    try:
        proposal = proposals.get(proposal_id)
    except Exception:  # noqa: BLE001 - nothing was decided or executed
        raise HTTPException(status_code=503, detail=STORE_DOWN)
    if proposal is None:
        # Without permission an unknown id looks like any other id, so ids cannot be probed.
        status, detail = (404, {"status": "not_found", "message": "Unknown proposal."}) \
            if actor.can_control_hardware else (403, DENIED)
        raise HTTPException(status_code=status, detail=detail)
    denied = proposals.check_permission(actor, proposal)
    if denied:
        raise HTTPException(status_code=403, detail=denied)
    return actor, proposal


@router.get("/pending")
def list_pending(limit: int = 50, current_user: dict = Depends(get_current_user)):
    # Only people who may decide proposals see them; ids are not handed to every logged-in account.
    if not Actor.from_user(current_user, "rest").can_control_hardware:
        raise HTTPException(status_code=403, detail=DENIED)
    return proposals.pending(limit)


@router.post("/{proposal_id}/confirm")
def confirm_action(proposal_id: str, req: ConfirmRequest, current_user: dict = Depends(get_current_user)):
    actor, proposal = _decider(current_user, proposal_id)
    try:
        require_pin(req.pin, key=f"user:{current_user.get('id')}")
    except HTTPException as exc:
        reason = "PIN attempts locked out" if exc.status_code == 429 else "invalid PIN"
        proposals.reject_pin(actor, proposal, f"{reason} (HTTP {exc.status_code})")
        raise
    return _respond(proposals.confirm(actor, proposal_id))


@router.post("/{proposal_id}/reject")
def reject_action(proposal_id: str, current_user: dict = Depends(get_current_user)):
    actor, _ = _decider(current_user, proposal_id)
    return _respond(proposals.reject(actor, proposal_id))
