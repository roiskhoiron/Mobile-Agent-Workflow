"""Domain events of the governance context."""

from __future__ import annotations

from dataclasses import dataclass

from agent.shared.kernel import DomainEvent


@dataclass(frozen=True)
class GateRequested(DomainEvent):
    gate_id: str
    run_id: str
    ticket_id: str
    role: str
    reason: str
    action: str


@dataclass(frozen=True)
class GateApproved(DomainEvent):
    gate_id: str
    run_id: str
    approver: str
    note: str = ""


@dataclass(frozen=True)
class GateRejected(DomainEvent):
    gate_id: str
    run_id: str
    approver: str
    note: str = ""


GOVERNANCE_EVENTS: tuple[type[DomainEvent], ...] = (GateRequested, GateApproved, GateRejected)
