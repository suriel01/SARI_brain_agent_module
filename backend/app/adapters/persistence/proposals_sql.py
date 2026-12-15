"""ProposalRepository over `pending_actions`. Deciding is one conditional UPDATE, so a proposal runs once."""
from typing import Callable, List, Optional

from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ...domain.proposals import EXPIRED, PENDING, Proposal
from ...models.models import PendingActionRow

LIST_MAX = 200


def _proposal(row: PendingActionRow) -> Proposal:
    return Proposal(id=row.id, tool=row.tool, args=dict(row.args or {}), origin=row.origin,
                    requested_by=row.requested_by, created_at=row.created_at, expires_at=row.expires_at,
                    status=row.status, decided_by=row.decided_by, decided_at=row.decided_at,
                    result_status=row.result_status, result_message=row.result_message)


class SqlProposalRepository:
    def __init__(self, session_factory: Callable[[], Session]):
        self._session_factory = session_factory

    def add(self, proposal: Proposal) -> bool:
        with self._session_factory() as session:
            session.add(PendingActionRow(
                id=proposal.id, tool=proposal.tool, args=dict(proposal.args), origin=proposal.origin[:20],
                requested_by=proposal.requested_by[:100], created_at=proposal.created_at,
                expires_at=proposal.expires_at, status=proposal.status))
            try:
                session.commit()
            except IntegrityError:
                session.rollback()
                return False
            return True

    def get(self, proposal_id: str) -> Optional[Proposal]:
        with self._session_factory() as session:
            row = session.get(PendingActionRow, proposal_id)
            return _proposal(row) if row is not None else None

    def decide(self, proposal_id: str, status: str, by: str, now: float) -> bool:
        with self._session_factory() as session:
            changed = session.execute(
                update(PendingActionRow)
                .where(PendingActionRow.id == proposal_id, PendingActionRow.status == PENDING,
                       PendingActionRow.expires_at > now)
                .values(status=status, decided_by=by[:100], decided_at=now)
            ).rowcount
            session.commit()
            return changed == 1

    def expire(self, proposal_id: str, now: float) -> None:
        with self._session_factory() as session:
            session.execute(
                update(PendingActionRow)
                .where(PendingActionRow.id == proposal_id, PendingActionRow.status == PENDING,
                       PendingActionRow.expires_at <= now)
                .values(status=EXPIRED, decided_at=now)
            )
            session.commit()

    def set_result(self, proposal_id: str, status: str, message: str) -> None:
        with self._session_factory() as session:
            session.execute(update(PendingActionRow).where(PendingActionRow.id == proposal_id)
                            .values(result_status=status[:20], result_message=(message or "")[:300]))
            session.commit()

    def list_open(self, now: float, limit: int = 50) -> List[Proposal]:
        limit = max(1, min(int(limit), LIST_MAX))
        with self._session_factory() as session:
            rows = (session.query(PendingActionRow)
                    .filter(PendingActionRow.status == PENDING, PendingActionRow.expires_at > now)
                    .order_by(PendingActionRow.created_at.desc()).limit(limit).all())
            return [_proposal(r) for r in rows]
