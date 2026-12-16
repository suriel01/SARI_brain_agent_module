"""Proposals: a physical action requested through language (chat, LLM, MCP) waits for a human.

A proposal is one physical tool plus its arguments. It expires after ``PROPOSAL_TTL_SECONDS`` and is
decided at most once (confirmed, rejected or expired); its id is the one-time nonce.
"""
from dataclasses import dataclass, field
from typing import Any, Dict, Optional

from .actions import ACTIVATE_SIREN, ALL_TOOLS, DEFAULT_SIREN_SECONDS, canonical_action

PROPOSAL_TTL_SECONDS = 60.0
# Same cap the siren service applies; a proposal outside it is refused instead of silently clamped.
MAX_SIREN_SECONDS = 300

PENDING = "pending"
CONFIRMED = "confirmed"
REJECTED = "rejected"
EXPIRED = "expired"


class ProposalError(ValueError):
    """The requested action cannot be proposed (unknown tool or out-of-range arguments)."""


@dataclass(frozen=True)
class Proposal:
    id: str
    tool: str  # canonical name, e.g. activate_siren
    args: Dict[str, Any] = field(default_factory=dict)
    origin: str = ""  # channel that asked: chat, llm, mcp
    requested_by: str = ""
    created_at: float = 0.0
    expires_at: float = 0.0
    status: str = PENDING
    decided_by: Optional[str] = None
    decided_at: Optional[float] = None
    result_status: Optional[str] = None
    result_message: Optional[str] = None

    def is_open(self, now: float) -> bool:
        return self.status == PENDING and now < self.expires_at

    def to_dict(self) -> dict:
        return {
            "id": self.id, "tool": self.tool, "args": dict(self.args), "origin": self.origin,
            "requested_by": self.requested_by, "created_at": self.created_at, "expires_at": self.expires_at,
            "status": self.status, "decided_by": self.decided_by, "decided_at": self.decided_at,
            "result_status": self.result_status, "result_message": self.result_message,
        }


def proposal_args(tool_name: str, args: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """The only arguments a proposal keeps, normalized, so the human confirms exactly what will run.

    ``activate_siren`` keeps ``duration_seconds`` (or the Spanish ``duracion_segundos``): a whole number of
    seconds in 1..MAX_SIREN_SECONDS, default DEFAULT_SIREN_SECONDS. Other tools take no arguments.
    """
    args = dict(args or {})
    if tool_name not in ACTIVATE_SIREN:
        return {}
    raw = args.get("duration_seconds", args.get("duracion_segundos", DEFAULT_SIREN_SECONDS))
    if isinstance(raw, bool) or not isinstance(raw, int) or not 1 <= raw <= MAX_SIREN_SECONDS:
        raise ProposalError(f"siren duration must be a whole number of seconds from 1 to {MAX_SIREN_SECONDS}")
    return {"duration_seconds": raw}


def new_proposal(proposal_id: str, tool_name: str, args: Dict[str, Any], *, origin: str, requested_by: str,
                 now: float, ttl: float = PROPOSAL_TTL_SECONDS) -> Proposal:
    if tool_name not in ALL_TOOLS:
        raise ProposalError(f"unknown physical tool: {tool_name!r}")
    return Proposal(id=proposal_id, tool=canonical_action(tool_name), args=proposal_args(tool_name, args), origin=origin,
                    requested_by=requested_by, created_at=now, expires_at=now + ttl)
