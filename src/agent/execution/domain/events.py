"""Domain events of the execution context. Fields are plain data so the event log can store them."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from agent.shared.kernel import DomainEvent


@dataclass(frozen=True)
class RunStarted(DomainEvent):
    run_id: str
    ticket_id: str
    role: str
    flow: str
    flow_step: int
    max_steps: int
    token_limit: int
    system_prompt: str = ""
    brief: str = ""
    tools: list[str] = field(default_factory=list)
    dry_run: bool = True


@dataclass(frozen=True)
class StepCompleted(DomainEvent):
    run_id: str
    index: int
    kind: str
    text: str = ""
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    tool_result: dict[str, Any] | None = None
    assistant_content: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    duration_ms: int = 0


@dataclass(frozen=True)
class ContextTrimmed(DomainEvent):
    run_id: str
    dropped_results: int
    estimated_tokens_before: int
    estimated_tokens_after: int


@dataclass(frozen=True)
class RunPaused(DomainEvent):
    run_id: str
    gate_id: str
    tool_call: dict[str, Any]


@dataclass(frozen=True)
class RunResumed(DomainEvent):
    run_id: str
    gate_id: str
    approved: bool


@dataclass(frozen=True)
class RunCompleted(DomainEvent):
    run_id: str
    summary: str


@dataclass(frozen=True)
class RunFailed(DomainEvent):
    run_id: str
    reason: str
    detail: str


EXECUTION_EVENTS: tuple[type[DomainEvent], ...] = (
    RunStarted,
    StepCompleted,
    ContextTrimmed,
    RunPaused,
    RunResumed,
    RunCompleted,
    RunFailed,
)
