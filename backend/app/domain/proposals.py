"""Proposals: a physical action requested through language (chat, LLM, MCP) waits for a human.

A proposal is one physical tool plus its arguments. It expires after ``PROPOSAL_TTL_SECONDS`` and is
decided at most once (confirmed, rejected or expired); its id is the one-time nonce.
"""
from dataclasses import dataclass, field
from typing import Any, Dict, Optional

from .actions import ALL_TOOLS, canonical_action

PROPOSAL_TTL_SECONDS = 60.0

PENDING = "pending"
CONFIRMED = "confirmed"
REJECTED = "rejected"
EXPIRED = "expired"


class ProposalError(ValueError):
    """The requested action cannot be proposed (unknown tool)."""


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


def new_proposal(proposal_id: str, tool_name: str, args: Dict[str, Any], *, origin: str, requested_by: str,
                 now: float, ttl: float = PROPOSAL_TTL_SECONDS) -> Proposal:
    if tool_name not in ALL_TOOLS:
        raise ProposalError(f"unknown physical tool: {tool_name!r}")
    return Proposal(id=proposal_id, tool=canonical_action(tool_name), args=dict(args or {}), origin=origin,
                    requested_by=requested_by, created_at=now, expires_at=now + ttl)
