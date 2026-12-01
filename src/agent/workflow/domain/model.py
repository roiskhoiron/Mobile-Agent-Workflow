"""Core domain: Epic, Ticket, Role, Skill, SkillFlow, Handoff.

Names follow the specs (see docs/glossary.md): an Epic is the spec's batch of tickets, a SkillFlow is
one command such as /develop-tiket, a Handoff is the artifact a role passes on (serah-terima).
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from types import MappingProxyType

from agent.shared.kernel import DomainError, DomainEvent
from agent.workflow.domain.events import HandoffProduced

_TICKET_ID = re.compile(r"^[A-Za-z][A-Za-z0-9]*-[0-9]+$")
_NAME = re.compile(r"^[a-z][a-z0-9-]*$")


@dataclass(frozen=True)
class TicketId:
    value: str

    def __post_init__(self) -> None:
        if not _TICKET_ID.match(self.value):
            raise DomainError(f"ticket id '{self.value}' must look like PROJ-123, GH-42 or GL-7")

    def __str__(self) -> str:
        return self.value


class TicketStatus(StrEnum):
    TODO = "todo"
    IN_PROGRESS = "in_progress"
    READY_TO_REVIEW = "ready_to_review"
    DONE = "done"


class HandoffStatus(StrEnum):
    READY = "ready"  # Siap
    NEEDS_ANSWER = "needs_answer"  # Butuh jawaban
    CANNOT = "cannot"  # Tidak bisa


@dataclass(frozen=True)
class Role:
    name: str
    description: str
    instructions: str
    model_hint: str = ""

    def __post_init__(self) -> None:
        if not _NAME.match(self.name):
            raise DomainError(f"role name '{self.name}' must be lowercase words joined by '-'")
        if not self.instructions.strip():
            raise DomainError(f"role '{self.name}' has no instructions")


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    instructions: str
    argument_hint: str = ""

    def __post_init__(self) -> None:
        if not _NAME.match(self.name):
            raise DomainError(f"skill name '{self.name}' must be lowercase words joined by '-'")
        if not self.instructions.strip():
            raise DomainError(f"skill '{self.name}' has no instructions")


@dataclass(frozen=True)
class FlowStep:
    role: str
    purpose: str
    produces: str
    next_status: TicketStatus | None = None
    gate: str | None = None
    shared_docs: tuple[str, ...] = ()


@dataclass(frozen=True)
class SkillFlow:
    name: str
    skill: str
    steps: tuple[FlowStep, ...]
    start_status: TicketStatus = TicketStatus.TODO

    def __post_init__(self) -> None:
        if not self.steps:
            raise DomainError(f"flow '{self.name}' has no steps")
        if any(s.next_status is TicketStatus.DONE for s in self.steps):
            raise DomainError(f"flow '{self.name}' cannot move a ticket to Done; only a human does that")

    def step(self, index: int) -> FlowStep:
        if not 0 <= index < len(self.steps):
            raise DomainError(f"flow '{self.name}' has no step {index}")
        return self.steps[index]

    def next_role(self, index: int) -> str | None:
        return self.steps[index + 1].role if index + 1 < len(self.steps) else None


@dataclass(frozen=True)
class Handoff:
    """What one role hands to the next: inputs it used, outputs it made, status, next role."""

    ticket_id: TicketId
    from_role: str
    kind: str
    status: HandoffStatus
    summary: str
    inputs: tuple[str, ...] = ()
    outputs: Mapping[str, str] = field(default_factory=dict)
    next_role: str | None = None
    questions: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "outputs", MappingProxyType(dict(self.outputs)))
        if not self.summary.strip():
            raise DomainError("a handoff needs a summary")
        if self.status is HandoffStatus.READY and not self.outputs:
            raise DomainError("a ready handoff must list at least one output")
        if self.status is HandoffStatus.NEEDS_ANSWER and not self.questions:
            raise DomainError("a handoff that needs answers must list the questions")

    def __deepcopy__(self, memo: dict[int, object]) -> Handoff:
        return self  # immutable value object


@dataclass
class Ticket:
    """Entity inside Epic. Change it only through Epic."""

    ticket_id: TicketId
    title: str
    status: TicketStatus = TicketStatus.TODO
    position: int = 0
    pending_gate: str | None = None
    active_run: str | None = None
    handoffs: list[Handoff] = field(default_factory=list)
    attempts: int = 0
    human_notes: list[str] = field(default_factory=list)


_AGENT_MOVES = {
    TicketStatus.TODO: {TicketStatus.IN_PROGRESS},
    TicketStatus.IN_PROGRESS: {TicketStatus.READY_TO_REVIEW, TicketStatus.TODO},
    TicketStatus.READY_TO_REVIEW: {TicketStatus.TODO},
    TicketStatus.DONE: set(),
}


class Epic:
    """Aggregate root: a batch of tickets carried through one SkillFlow."""

    def __init__(self, epic_id: str, flow: str) -> None:
        if not _NAME.match(epic_id) and not _TICKET_ID.match(epic_id):
            raise DomainError(f"epic id '{epic_id}' must be lowercase words joined by '-' or a ticket id")
        self.epic_id = epic_id
        self.flow = flow
        self.tickets: dict[str, Ticket] = {}
        self._new_events: list[DomainEvent] = []

    def add_ticket(self, ticket_id: TicketId, title: str, status: TicketStatus = TicketStatus.TODO) -> Ticket:
        if str(ticket_id) in self.tickets:
            raise DomainError(f"ticket {ticket_id} is already in epic {self.epic_id}")
        ticket = Ticket(ticket_id, title, status)
        self.tickets[str(ticket_id)] = ticket
        return ticket

    def ticket(self, ticket_id: str) -> Ticket:
        try:
            return self.tickets[ticket_id]
        except KeyError:
            raise DomainError(f"ticket {ticket_id} is not in epic {self.epic_id}") from None

    def start_step(self, ticket_id: str, run_id: str) -> None:
        ticket = self.ticket(ticket_id)
        if ticket.pending_gate:
            raise DomainError(f"ticket {ticket_id} is waiting for gate {ticket.pending_gate}")
        ticket.active_run = run_id
        ticket.attempts += 1

    def await_gate(self, ticket_id: str, gate_id: str) -> None:
        ticket = self.ticket(ticket_id)
        if ticket.pending_gate and ticket.pending_gate != gate_id:
            raise DomainError(f"ticket {ticket_id} already waits for gate {ticket.pending_gate}")
        ticket.pending_gate = gate_id

    def clear_gate(self, ticket_id: str, gate_id: str, human_note: str = "", retry: bool = False) -> None:
        """A human decided the gate. Their note travels with the ticket; `retry` starts the step afresh."""
        ticket = self.ticket(ticket_id)
        if ticket.pending_gate != gate_id:
            raise DomainError(f"ticket {ticket_id} is not waiting for gate {gate_id}")
        ticket.pending_gate = None
        if human_note.strip():
            ticket.human_notes.append(human_note.strip())
        if retry:
            ticket.attempts = 0
            ticket.active_run = None

    def find_ticket_by_run(self, run_id: str) -> Ticket | None:
        return next((t for t in self.tickets.values() if t.active_run == run_id), None)

    def record_handoff(self, flow: SkillFlow, handoff: Handoff) -> None:
        ticket = self.ticket(str(handoff.ticket_id))
        if ticket.pending_gate:
            raise DomainError(f"ticket {ticket.ticket_id} cannot advance while gate {ticket.pending_gate} is pending")
        step = flow.step(ticket.position)
        if handoff.from_role != step.role:
            raise DomainError(
                f"step {ticket.position} of '{flow.name}' belongs to '{step.role}', not '{handoff.from_role}'"
            )
        expected_next = flow.next_role(ticket.position)
        if handoff.status is HandoffStatus.READY and handoff.next_role not in (None, expected_next):
            raise DomainError(f"handoff names next role '{handoff.next_role}', flow expects '{expected_next}'")
        ticket.handoffs.append(handoff)
        ticket.active_run = None
        if handoff.status is HandoffStatus.READY:
            ticket.position += 1
            ticket.attempts = 0
            if step.next_status is not None:
                self._move(ticket, step.next_status)
        self._new_events.append(
            HandoffProduced(
                str(handoff.ticket_id), handoff.from_role, handoff.kind, handoff.status.value, handoff.next_role or ""
            )
        )

    def mark_done(self, ticket_id: str, by_human: bool) -> None:
        ticket = self.ticket(ticket_id)
        if not by_human:
            raise DomainError("only a human moves a ticket to Done")
        if ticket.pending_gate:
            raise DomainError(f"ticket {ticket_id} cannot be done while gate {ticket.pending_gate} is pending")
        if ticket.status is not TicketStatus.READY_TO_REVIEW:
            raise DomainError(f"ticket {ticket_id} must be Ready To Review before Done")
        ticket.status = TicketStatus.DONE

    def is_flow_finished(self, flow: SkillFlow, ticket_id: str) -> bool:
        return self.ticket(ticket_id).position >= len(flow.steps)

    def pull_events(self) -> list[DomainEvent]:
        events, self._new_events = self._new_events, []
        return events

    @staticmethod
    def _move(ticket: Ticket, target: TicketStatus) -> None:
        if target is ticket.status:
            return
        if target not in _AGENT_MOVES[ticket.status]:
            raise DomainError(f"an agent cannot move {ticket.ticket_id} from {ticket.status.value} to {target.value}")
        ticket.status = target
