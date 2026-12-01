"""The Run aggregate: one role working on one flow step of one ticket.

A Run owns its Steps. Every change goes through a method that checks the invariants and records a
domain event; `Run.replay` rebuilds the same state from those events.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from agent.execution.domain.events import (
    ContextTrimmed,
    RunCompleted,
    RunFailed,
    RunPaused,
    RunResumed,
    RunStarted,
    StepCompleted,
)
from agent.execution.domain.values import RunId, StopReason, TokenBudget, ToolCall, ToolResult
from agent.shared.kernel import DomainError, DomainEvent


class RunStatus(StrEnum):
    RUNNING = "running"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"


class StepKind(StrEnum):
    MODEL = "model"
    TOOL = "tool"


@dataclass(frozen=True)
class Step:
    index: int
    kind: StepKind
    text: str = ""
    tool_calls: tuple[ToolCall, ...] = ()
    tool_result: ToolResult | None = None
    assistant_content: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    duration_ms: int = 0

    def __post_init__(self) -> None:
        if self.kind is StepKind.TOOL and self.tool_result is None:
            raise DomainError("a tool step must carry a tool result")
        if self.kind is StepKind.MODEL and self.tool_result is not None:
            raise DomainError("a model step cannot carry a tool result")


@dataclass(frozen=True)
class RunInstructions:
    """What the role was told. Stored in RunStarted so a resume rebuilds the same conversation."""

    system_prompt: str
    brief: str
    tools: tuple[str, ...]
    dry_run: bool = True

    def __post_init__(self) -> None:
        if not self.system_prompt.strip() or not self.brief.strip():
            raise DomainError("a run needs a system prompt and a brief")


@dataclass(frozen=True)
class PendingGate:
    gate_id: str
    tool_call: ToolCall


class Run:
    def __init__(
        self,
        run_id: RunId,
        ticket_id: str,
        role: str,
        flow: str,
        flow_step: int,
        max_steps: int,
        budget: TokenBudget,
        instructions: RunInstructions,
    ) -> None:
        if max_steps <= 0:
            raise DomainError("max_steps must be positive")
        if not ticket_id or not role or not flow:
            raise DomainError("a run needs a ticket, a role and a flow")
        self.run_id = run_id
        self.ticket_id = ticket_id
        self.role = role
        self.flow = flow
        self.flow_step = flow_step
        self.max_steps = max_steps
        self.budget = budget
        self.instructions = instructions
        self.dropped_results = 0
        self.status = RunStatus.RUNNING
        self.stop_reason: StopReason | None = None
        self.steps: list[Step] = []
        self.pending_gate: PendingGate | None = None
        self.summary = ""
        self.trims = 0
        self._new_events: list[DomainEvent] = []

    # ---- factory / rehydration -------------------------------------------------------------------
    @classmethod
    def start(
        cls,
        run_id: RunId,
        ticket_id: str,
        role: str,
        flow: str,
        flow_step: int,
        max_steps: int,
        budget: TokenBudget,
        instructions: RunInstructions,
    ) -> Run:
        run = cls(run_id, ticket_id, role, flow, flow_step, max_steps, budget, instructions)
        run._record(
            RunStarted(
                str(run_id),
                ticket_id,
                role,
                flow,
                flow_step,
                max_steps,
                budget.limit,
                instructions.system_prompt,
                instructions.brief,
                list(instructions.tools),
                instructions.dry_run,
            )
        )
        return run

    @classmethod
    def replay(cls, events: list[DomainEvent]) -> Run:
        if not events or not isinstance(events[0], RunStarted):
            raise DomainError("a run's history must begin with RunStarted")
        first = events[0]
        run = cls(
            RunId(first.run_id),
            first.ticket_id,
            first.role,
            first.flow,
            first.flow_step,
            first.max_steps,
            TokenBudget(first.token_limit),
            RunInstructions(first.system_prompt, first.brief, tuple(first.tools), first.dry_run),
        )
        for event in events[1:]:
            run._apply(event)
        return run

    # ---- queries ---------------------------------------------------------------------------------
    @property
    def is_stopped(self) -> bool:
        return self.status is not RunStatus.RUNNING

    @property
    def has_step_room(self) -> bool:
        return len(self.steps) < self.max_steps

    def unanswered_tool_calls(self) -> tuple[ToolCall, ...]:
        """Tool calls of the last model step that have no result yet (e.g. after a crash)."""
        last_model = next((s for s in reversed(self.steps) if s.kind is StepKind.MODEL), None)
        if last_model is None:
            return ()
        answered = {s.tool_result.call_id for s in self.steps[last_model.index + 1 :] if s.tool_result}
        return tuple(c for c in last_model.tool_calls if c.call_id not in answered)

    def pull_events(self) -> list[DomainEvent]:
        events, self._new_events = self._new_events, []
        return events

    # ---- commands --------------------------------------------------------------------------------
    def record_model_step(
        self,
        text: str,
        tool_calls: tuple[ToolCall, ...],
        assistant_content: str,
        input_tokens: int,
        output_tokens: int,
        duration_ms: int,
    ) -> Step:
        self._require_running("add a step")
        self._require_room()
        self._record(
            StepCompleted(
                str(self.run_id),
                len(self.steps),
                StepKind.MODEL.value,
                text,
                [c.to_dict() for c in tool_calls],
                None,
                assistant_content,
                input_tokens,
                output_tokens,
                duration_ms,
            )
        )
        return self.steps[-1]

    def record_tool_step(self, result: ToolResult, duration_ms: int) -> Step:
        self._require_running("add a step")
        self._require_room()
        if result.call_id not in {c.call_id for c in self.unanswered_tool_calls()}:
            raise DomainError(f"tool result '{result.call_id}' does not answer an open tool call")
        self._record(
            StepCompleted(
                str(self.run_id),
                len(self.steps),
                StepKind.TOOL.value,
                tool_result=result.to_dict(),
                duration_ms=duration_ms,
            )
        )
        return self.steps[-1]

    def note_context_trimmed(self, dropped_results: int, before: int, after: int) -> None:
        self._require_running("trim context")
        self._record(ContextTrimmed(str(self.run_id), dropped_results, before, after))

    def pause_for_gate(self, gate_id: str, tool_call: ToolCall) -> None:
        self._require_running("pause")
        if tool_call.call_id not in {c.call_id for c in self.unanswered_tool_calls()}:
            raise DomainError("a run can only pause on an open tool call")
        self._record(RunPaused(str(self.run_id), gate_id, tool_call.to_dict()))

    def resume(self, gate_id: str, approved: bool) -> ToolCall:
        if self.status is not RunStatus.PAUSED or self.pending_gate is None:
            raise DomainError("only a run paused at a gate can resume")
        if self.pending_gate.gate_id != gate_id:
            raise DomainError(f"run is waiting for gate '{self.pending_gate.gate_id}', not '{gate_id}'")
        call = self.pending_gate.tool_call
        self._record(RunResumed(str(self.run_id), gate_id, approved))
        return call

    def complete(self, summary: str) -> None:
        self._require_running("complete")
        if self.unanswered_tool_calls():
            raise DomainError("a run cannot complete while tool calls are unanswered")
        self._record(RunCompleted(str(self.run_id), summary))

    def fail(self, reason: StopReason, detail: str) -> None:
        if reason in (StopReason.COMPLETED, StopReason.GATE_PENDING):
            raise DomainError(f"'{reason.value}' is not a failure")
        if self.status in (RunStatus.COMPLETED, RunStatus.FAILED):
            raise DomainError("a finished run cannot fail again")
        self._record(RunFailed(str(self.run_id), reason.value, detail))

    # ---- internals -------------------------------------------------------------------------------
    def _require_running(self, action: str) -> None:
        if self.status is not RunStatus.RUNNING:
            raise DomainError(f"cannot {action}: run {self.run_id} is {self.status.value}")

    def _require_room(self) -> None:
        if not self.has_step_room:
            raise DomainError(f"cannot add a step: run {self.run_id} reached max_steps={self.max_steps}")

    def _record(self, event: DomainEvent) -> None:
        self._apply(event)
        self._new_events.append(event)

    def _apply(self, event: DomainEvent) -> None:
        if isinstance(event, StepCompleted):
            kind = StepKind(event.kind)
            result = ToolResult.from_dict(event.tool_result) if event.tool_result else None
            self.steps.append(
                Step(
                    event.index,
                    kind,
                    event.text,
                    tuple(ToolCall.from_dict(c) for c in event.tool_calls),
                    result,
                    event.assistant_content,
                    event.input_tokens,
                    event.output_tokens,
                    event.duration_ms,
                )
            )
            if kind is StepKind.MODEL:
                self.budget = self.budget.consume(event.input_tokens + event.output_tokens)
        elif isinstance(event, ContextTrimmed):
            self.trims += 1
            self.dropped_results = max(self.dropped_results, event.dropped_results)
        elif isinstance(event, RunPaused):
            self.status = RunStatus.PAUSED
            self.stop_reason = StopReason.GATE_PENDING
            self.pending_gate = PendingGate(event.gate_id, ToolCall.from_dict(event.tool_call))
        elif isinstance(event, RunResumed):
            self.status = RunStatus.RUNNING
            self.stop_reason = None
            self.pending_gate = None
        elif isinstance(event, RunCompleted):
            self.status = RunStatus.COMPLETED
            self.stop_reason = StopReason.COMPLETED
            self.summary = event.summary
        elif isinstance(event, RunFailed):
            self.status = RunStatus.FAILED
            self.stop_reason = StopReason(event.reason)
            self.summary = event.detail
        elif not isinstance(event, RunStarted):
            raise DomainError(f"run cannot apply event {type(event).__name__}")
