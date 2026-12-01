"""The agent loop, and the two execution use cases built on it (start a role run, continue a run).

model -> tool_use -> policy check -> execute -> tool_result -> record event -> repeat, until a StopReason.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from agent.execution.application.conversation import build_messages, estimate_tokens, trim_messages
from agent.execution.application.ports import (
    Clock,
    GateDesk,
    Limits,
    ModelError,
    ModelPort,
    ModelRequest,
    PermissionCheck,
    RunOutcome,
    RunRepository,
    ToolContext,
    ToolPort,
)
from agent.execution.domain.run import Run, RunInstructions, RunStatus, StepKind
from agent.execution.domain.values import RunId, StopReason, TokenBudget, ToolCall, ToolResult

HANDOFF_TOOL = "submit_handoff"
DENIED_PREFIX = "DENIED by policy: "


@dataclass(frozen=True)
class LoopDeps:
    model: ModelPort
    tools: ToolPort
    permissions: PermissionCheck
    gates: GateDesk
    runs: RunRepository
    clock: Clock
    limits: Limits


def drive(run: Run, deps: LoopDeps) -> RunOutcome:
    """Run the loop until the run stops. Saves after every step."""
    while not run.is_stopped:
        if run.budget.exceeded:  # checked first: no tool runs once the budget is spent
            _stop(run, deps, StopReason.TOKEN_BUDGET, f"used {run.budget.used} of {run.budget.limit} tokens")
            break
        for call in run.unanswered_tool_calls():  # after a crash, or calls not yet handled
            if not _handle_call(run, call, deps) or run.is_stopped:
                return outcome(run)
        if not run.has_step_room:
            _stop(run, deps, StopReason.MAX_STEPS, f"reached max_steps={run.max_steps}")
        else:
            _model_turn(run, deps)
    return outcome(run)


def _model_turn(run: Run, deps: LoopDeps) -> None:
    messages, dropped = trim_messages(
        build_messages(run), deps.limits.context_limit_tokens, deps.limits.keep_recent_results
    )
    if dropped > run.dropped_results:
        run.note_context_trimmed(dropped, estimate_tokens(build_messages(run)), estimate_tokens(messages))
    request = ModelRequest(run.role, run.instructions.system_prompt, messages, deps.tools.specs(run.instructions.tools))
    started = deps.clock.monotonic_ms()
    try:
        reply = deps.model.complete(request)
    except ModelError as exc:
        _stop(run, deps, StopReason.FATAL_ERROR, f"model error: {exc}")
        return
    run.record_model_step(
        reply.text,
        reply.tool_calls,
        json.dumps(reply.assistant_content, ensure_ascii=False),
        reply.input_tokens,
        reply.output_tokens,
        deps.clock.monotonic_ms() - started,
    )
    deps.runs.save(run)
    if reply.stop == "refusal":
        _stop(run, deps, StopReason.FATAL_ERROR, "the model declined the request")
    elif not reply.tool_calls:
        run.complete(reply.text.strip() or "(no final text)")
        deps.runs.save(run)


def _handle_call(run: Run, call: ToolCall, deps: LoopDeps) -> bool:
    """Returns False when the run paused or stopped on this call."""
    if not run.has_step_room:
        _stop(run, deps, StopReason.MAX_STEPS, f"reached max_steps={run.max_steps}")
        return False
    try:
        effect = deps.tools.describe(call)
    except ValueError as exc:
        _record(run, deps, ToolResult(call.call_id, f"ERROR: {exc}", is_error=True), 0)
        return True
    answer = deps.permissions.check(run.role, call.name, effect)
    if answer.verdict == "deny":
        _record(run, deps, ToolResult(call.call_id, DENIED_PREFIX + answer.reason, is_error=True), 0)
        if _denials(run) >= deps.limits.max_policy_denials:
            _stop(run, deps, StopReason.POLICY_DENIED, f"{_denials(run)} tool calls denied by policy")
            return False
        return True
    if answer.verdict == "needs_approval":
        gate_id = deps.gates.open_gate(
            str(run.run_id), run.ticket_id, run.role, answer.reason, f"{call.name} {call.summary()}"
        )
        run.pause_for_gate(gate_id, call)
        deps.runs.save(run)
        return False
    _execute(run, call, deps)
    return True


def _execute(run: Run, call: ToolCall, deps: LoopDeps) -> None:
    started = deps.clock.monotonic_ms()
    context = ToolContext(str(run.run_id), run.ticket_id, run.role, run.instructions.dry_run)
    try:
        result = deps.tools.execute(call, context)
    except Exception as exc:  # a failing tool is reported to the model, never crashes the loop
        result = ToolResult(call.call_id, f"ERROR: {type(exc).__name__}: {exc}", is_error=True)
    _record(run, deps, result, deps.clock.monotonic_ms() - started)


def _record(run: Run, deps: LoopDeps, result: ToolResult, duration_ms: int) -> None:
    run.record_tool_step(result, duration_ms)
    deps.runs.save(run)


def _stop(run: Run, deps: LoopDeps, reason: StopReason, detail: str) -> None:
    run.fail(reason, detail)
    deps.runs.save(run)


def _denials(run: Run) -> int:
    return sum(1 for s in run.steps if s.tool_result and s.tool_result.content.startswith(DENIED_PREFIX))


def submitted_handoff(run: Run) -> dict[str, Any] | None:
    """Arguments of the last successful submit_handoff call, if any."""
    ok = {s.tool_result.call_id for s in run.steps if s.tool_result and not s.tool_result.is_error}
    for step in reversed(run.steps):
        if step.kind is StepKind.MODEL:
            for call in reversed(step.tool_calls):
                if call.name == HANDOFF_TOOL and call.call_id in ok:
                    return dict(call.arguments)
    return None


def outcome(run: Run) -> RunOutcome:
    return RunOutcome(
        run_id=str(run.run_id),
        status=run.status.value,
        stop_reason=run.stop_reason.value if run.stop_reason else None,
        summary=run.summary,
        gate_id=run.pending_gate.gate_id if run.pending_gate else None,
        handoff=submitted_handoff(run),
        tokens_used=run.budget.used,
        steps=len(run.steps),
    )


# ---- use cases ------------------------------------------------------------------------------------
@dataclass(frozen=True)
class RoleAssignment:
    run_id: str
    ticket_id: str
    role: str
    flow: str
    flow_step: int
    system_prompt: str
    brief: str
    tools: tuple[str, ...]
    dry_run: bool = True


class ExecuteRole:
    """Start a new run for one role on one flow step, and drive it until it stops."""

    def __init__(self, deps: LoopDeps) -> None:
        self.deps = deps

    def __call__(self, assignment: RoleAssignment) -> RunOutcome:
        limits = self.deps.limits
        run = Run.start(
            RunId(assignment.run_id),
            assignment.ticket_id,
            assignment.role,
            assignment.flow,
            assignment.flow_step,
            limits.max_steps,
            TokenBudget(limits.token_budget),
            RunInstructions(assignment.system_prompt, assignment.brief, assignment.tools, assignment.dry_run),
        )
        self.deps.runs.save(run)
        return drive(run, self.deps)


class ContinueRun:
    """Continue a run: resolve its gate if one was decided, re-run unanswered calls, then keep looping."""

    def __init__(self, deps: LoopDeps) -> None:
        self.deps = deps

    def __call__(self, run_id: str) -> RunOutcome:
        run = self.deps.runs.get(run_id)
        if run.status is RunStatus.PAUSED and run.pending_gate is not None:
            status, note = self.deps.gates.status(run.pending_gate.gate_id)
            if status == "pending":
                return outcome(run)
            call = run.resume(run.pending_gate.gate_id, approved=status == "approved")
            self.deps.runs.save(run)
            if status == "approved":
                _execute(run, call, self.deps)
            else:
                reason = f"REJECTED by a human at the gate. {note}".strip()
                _record(run, self.deps, ToolResult(call.call_id, reason, is_error=True), 0)
        if run.is_stopped:
            return outcome(run)
        return drive(run, self.deps)

    def status(self, run_id: str) -> RunOutcome:
        return outcome(self.deps.runs.get(run_id))
