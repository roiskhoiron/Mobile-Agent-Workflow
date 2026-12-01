"""Ports of the workflow context."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

from agent.workflow.domain.model import Epic, Role, Skill, SkillFlow


class SpecRepository(Protocol):
    """Roles, skills and flows, loaded from the spec files and config/runtime.yaml."""

    def roles(self) -> dict[str, Role]: ...

    def skills(self) -> dict[str, Skill]: ...

    def flows(self) -> dict[str, SkillFlow]: ...

    def shared_doc(self, name: str) -> str: ...

    def preamble(self) -> str: ...


class EpicRepository(Protocol):
    def get(self, epic_id: str) -> Epic: ...

    def exists(self, epic_id: str) -> bool: ...

    def save(self, epic: Epic) -> None: ...

    def all(self) -> list[Epic]: ...


@dataclass(frozen=True)
class TicketData:
    ticket_id: str
    title: str
    body: str
    status: str


class TicketPlatformPort(Protocol):
    def fetch(self, ticket_id: str) -> TicketData: ...

    def set_status(self, ticket_id: str, status: str, note: str, dry_run: bool) -> str: ...


class DocsPlatformPort(Protocol):
    def publish(self, ticket_id: str, name: str, content: str, dry_run: bool) -> str:
        """Write a report/handoff document. Returns its location (or what it would be in dry-run)."""
        ...


@dataclass(frozen=True)
class RoleTask:
    run_id: str
    ticket_id: str
    role: str
    flow: str
    flow_step: int
    system_prompt: str
    brief: str
    tools: tuple[str, ...]
    dry_run: bool


@dataclass(frozen=True)
class RoleResult:
    run_id: str
    status: str  # running | paused | completed | failed
    stop_reason: str | None
    summary: str
    gate_id: str | None = None
    handoff: dict[str, Any] | None = None
    tokens_used: int = 0
    steps: int = 0


class RoleRunner(Protocol):
    def start(self, task: RoleTask) -> RoleResult: ...

    def resume(self, run_id: str) -> RoleResult: ...

    def status(self, run_id: str) -> RoleResult: ...


class WorkflowGates(Protocol):
    def open_gate(self, run_id: str, ticket_id: str, role: str, reason: str, action: str) -> str: ...

    def status(self, gate_id: str) -> tuple[str, str]: ...


class IdSource(Protocol):
    def new_run_id(self, ticket_id: str, role: str) -> str: ...


@dataclass(frozen=True)
class FlowSettings:
    dry_run: bool = True
    retry_limit: int = 2
    tools_by_role: dict[str, tuple[str, ...]] = field(default_factory=dict)


@dataclass(frozen=True)
class TicketReport:
    ticket_id: str
    flow: str
    state: str  # finished | paused | escalated | halted
    status: str
    position: int
    total_steps: int
    gate_id: str | None = None
    last_run: str | None = None
    notes: tuple[str, ...] = ()
