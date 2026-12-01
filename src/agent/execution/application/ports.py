"""Ports of the execution context. Adapters live in infrastructure or integration.

Message blocks are plain dicts in a neutral shape:
  {"type": "text", "text": ...}
  {"type": "tool_result", "tool_use_id": ..., "content": ..., "is_error": bool}
Assistant content comes back from the ModelPort as an opaque list of dicts that the same adapter
understands; the application stores it and passes it back unchanged.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

from agent.execution.domain.run import Run
from agent.execution.domain.values import ToolCall, ToolResult


class ModelError(Exception):
    def __init__(self, message: str, transient: bool = False) -> None:
        super().__init__(message)
        self.transient = transient


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    input_schema: dict[str, Any]


@dataclass(frozen=True)
class ModelRequest:
    role: str
    system: str
    messages: list[dict[str, Any]]
    tools: list[ToolSpec]


@dataclass(frozen=True)
class ModelReply:
    text: str
    tool_calls: tuple[ToolCall, ...]
    assistant_content: list[dict[str, Any]]
    input_tokens: int
    output_tokens: int
    stop: str = "end_turn"


class ModelPort(Protocol):
    def complete(self, request: ModelRequest) -> ModelReply: ...


@dataclass(frozen=True)
class ToolEffect:
    """What a call is about to do, for the permission check."""

    effect: str  # read | write | command | ticket_read | ticket_write | handoff
    paths: tuple[str, ...] = ()
    command: str | None = None


@dataclass(frozen=True)
class ToolContext:
    run_id: str
    ticket_id: str
    role: str
    dry_run: bool


class ToolPort(Protocol):
    def specs(self, names: tuple[str, ...]) -> list[ToolSpec]: ...

    def describe(self, call: ToolCall) -> ToolEffect:
        """Raise ValueError for an unknown tool or invalid input."""
        ...

    def execute(self, call: ToolCall, context: ToolContext) -> ToolResult: ...


@dataclass(frozen=True)
class PermissionAnswer:
    verdict: str  # allow | deny | needs_approval
    reason: str


class PermissionCheck(Protocol):
    def check(self, role: str, tool: str, effect: ToolEffect) -> PermissionAnswer: ...


class GateDesk(Protocol):
    def open_gate(self, run_id: str, ticket_id: str, role: str, reason: str, action: str) -> str: ...

    def status(self, gate_id: str) -> tuple[str, str]:
        """(pending | approved | rejected, note)."""
        ...


class RunRepository(Protocol):
    def save(self, run: Run) -> None: ...

    def get(self, run_id: str) -> Run: ...

    def exists(self, run_id: str) -> bool: ...


class Clock(Protocol):
    def now(self) -> str: ...

    def monotonic_ms(self) -> int: ...


@dataclass(frozen=True)
class Limits:
    max_steps: int = 30
    token_budget: int = 200_000
    context_limit_tokens: int = 150_000
    keep_recent_results: int = 4
    max_policy_denials: int = 3


@dataclass(frozen=True)
class RunOutcome:
    run_id: str
    status: str
    stop_reason: str | None
    summary: str
    gate_id: str | None = None
    handoff: dict[str, Any] | None = None
    tokens_used: int = 0
    steps: int = 0
    notes: tuple[str, ...] = field(default_factory=tuple)
