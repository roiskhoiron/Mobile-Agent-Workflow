"""Domain events of the workflow context."""

from __future__ import annotations

from dataclasses import dataclass

from agent.shared.kernel import DomainEvent


@dataclass(frozen=True)
class HandoffProduced(DomainEvent):
    ticket_id: str
    from_role: str
    kind: str
    status: str
    next_role: str
