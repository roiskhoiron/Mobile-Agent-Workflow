"""Gate and Approval: a pause only a human can resolve ("Selalu berhenti dan tanya")."""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum

from agent.governance.domain.events import GateApproved, GateRejected, GateRequested
from agent.shared.kernel import DomainError, DomainEvent

_GATE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{2,100}$")


class GateStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


@dataclass(frozen=True)
class Approval:
    approver: str
    approved: bool
    note: str = ""

    def __post_init__(self) -> None:
        if not self.approver.strip():
            raise DomainError("an approval needs the name of the human who decided")


class Gate:
    def __init__(self, gate_id: str, run_id: str, ticket_id: str, role: str, reason: str, action: str) -> None:
        if not _GATE_ID.match(gate_id):
            raise DomainError(f"invalid gate id '{gate_id}'")
        if not reason:
            raise DomainError("a gate needs a reason")
        self.gate_id = gate_id
        self.run_id = run_id
        self.ticket_id = ticket_id
        self.role = role
        self.reason = reason
        self.action = action
        self.status = GateStatus.PENDING
        self.approval: Approval | None = None
        self._new_events: list[DomainEvent] = []

    @classmethod
    def request(cls, gate_id: str, run_id: str, ticket_id: str, role: str, reason: str, action: str) -> Gate:
        gate = cls(gate_id, run_id, ticket_id, role, reason, action)
        gate._new_events.append(GateRequested(gate_id, run_id, ticket_id, role, reason, action))
        return gate

    @classmethod
    def replay(cls, events: list[DomainEvent]) -> Gate:
        first = events[0] if events else None
        if not isinstance(first, GateRequested):
            raise DomainError("a gate's history must begin with GateRequested")
        gate = cls(first.gate_id, first.run_id, first.ticket_id, first.role, first.reason, first.action)
        for event in events[1:]:
            if isinstance(event, (GateApproved, GateRejected)):
                gate._decide(Approval(event.approver, isinstance(event, GateApproved), event.note))
        return gate

    def approve(self, approval: Approval) -> None:
        if not approval.approved:
            raise DomainError("use reject() for a rejection")
        self._decide(approval)
        self._new_events.append(GateApproved(self.gate_id, self.run_id, approval.approver, approval.note))

    def reject(self, approval: Approval) -> None:
        if approval.approved:
            raise DomainError("use approve() for an approval")
        self._decide(approval)
        self._new_events.append(GateRejected(self.gate_id, self.run_id, approval.approver, approval.note))

    def _decide(self, approval: Approval) -> None:
        if self.status is not GateStatus.PENDING:
            raise DomainError(f"gate {self.gate_id} is already {self.status.value}")
        if approval.approver == self.role:
            raise DomainError("the role that requested a gate cannot approve it")
        self.status = GateStatus.APPROVED if approval.approved else GateStatus.REJECTED
        self.approval = approval

    def pull_events(self) -> list[DomainEvent]:
        events, self._new_events = self._new_events, []
        return events
