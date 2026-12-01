"""In-memory adapters and a scripted fake ModelPort for application tests."""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Any

from agent.execution.application.agent_loop import ContinueRun, ExecuteRole, LoopDeps
from agent.execution.application.ports import (
    Limits,
    ModelError,
    ModelReply,
    ModelRequest,
    ToolContext,
    ToolEffect,
    ToolSpec,
)
from agent.execution.domain.run import Run
from agent.execution.domain.values import ToolCall, ToolResult
from agent.execution.infrastructure.governance_bridge import GateDeskBridge, PermissionBridge
from agent.governance.application.services import GateService, PermissionService
from agent.governance.domain.gate import Gate, GateStatus
from agent.governance.domain.policy import PathScope, PermissionPolicy
from agent.shared.kernel import DomainError, DomainEvent
from agent.workflow.application.orchestration import FlowRunner
from agent.workflow.application.ports import FlowSettings, TicketData
from agent.workflow.domain.model import Epic, FlowStep, Role, Skill, SkillFlow, TicketStatus
from agent.workflow.infrastructure.bridges import RoleRunnerBridge, WorkflowGatesBridge


class MemoryRuns:
    def __init__(self) -> None:
        self.events: dict[str, list[DomainEvent]] = {}

    def save(self, run: Run) -> None:
        self.events.setdefault(str(run.run_id), []).extend(run.pull_events())

    def get(self, run_id: str) -> Run:
        return Run.replay(list(self.events[run_id]))

    def exists(self, run_id: str) -> bool:
        return run_id in self.events


class MemoryGates:
    def __init__(self) -> None:
        self.events: dict[str, list[DomainEvent]] = {}

    def save(self, gate: Gate) -> None:
        self.events.setdefault(gate.gate_id, []).extend(gate.pull_events())

    def get(self, gate_id: str) -> Gate:
        if gate_id not in self.events:
            raise DomainError(f"no gate {gate_id}")
        return Gate.replay(list(self.events[gate_id]))

    def next_gate_id(self, run_id: str) -> str:
        n = sum(1 for g in self.events if g.startswith(run_id + ".gate")) + 1
        return f"{run_id}.gate{n}"

    def pending(self) -> list[Gate]:
        return [g for g in (self.get(i) for i in self.events) if g.status is GateStatus.PENDING]


class FakeClock:
    def __init__(self) -> None:
        self.t = 0

    def now(self) -> str:
        return "2026-12-01T00:00:00Z"

    def monotonic_ms(self) -> int:
        self.t += 5
        return self.t


@dataclass
class Turn:
    text: str = ""
    calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    tokens: tuple[int, int] = (100, 20)
    error: str | None = None


class ScriptedModel:
    """Turn n for a role = the n-th assistant message of that role's conversation (stateless, resume-safe)."""

    def __init__(self, script: dict[str, list[Turn]]) -> None:
        self.script = script
        self.requests: list[ModelRequest] = []

    def complete(self, request: ModelRequest) -> ModelReply:
        self.requests.append(request)
        index = sum(1 for m in request.messages if m["role"] == "assistant")
        turns = self.script.get(request.role, [])
        if index >= len(turns):
            return ModelReply("nothing left in the script", (), [{"type": "text", "text": "done"}], 10, 1)
        turn = turns[index]
        if turn.error:
            raise ModelError(turn.error)
        calls = tuple(ToolCall(f"{request.role}-{index}-{i}", n, a) for i, (n, a) in enumerate(turn.calls))
        content: list[dict[str, Any]] = [{"type": "text", "text": turn.text}] if turn.text else []
        content += [{"type": "tool_use", "id": c.call_id, "name": c.name, "input": dict(c.arguments)} for c in calls]
        return ModelReply(turn.text, calls, content, *turn.tokens)


EFFECTS = {
    "read_file": "read",
    "write_file": "write",
    "run_command": "command",
    "ticket_update": "ticket_write",
    "submit_handoff": "handoff",
}


class FakeTools:
    def __init__(self) -> None:
        self.executed: list[ToolCall] = []
        self.fail_on: set[str] = set()

    def specs(self, names: tuple[str, ...]) -> list[ToolSpec]:
        return [ToolSpec(n, f"{n} tool", {"type": "object"}) for n in names]

    def describe(self, call: ToolCall) -> ToolEffect:
        if call.name not in EFFECTS:
            raise ValueError(f"unknown tool '{call.name}'")
        path = call.arguments.get("path")
        return ToolEffect(EFFECTS[call.name], (str(path),) if path else (), call.arguments.get("command"))

    def execute(self, call: ToolCall, context: ToolContext) -> ToolResult:
        self.executed.append(call)
        if call.name in self.fail_on:
            raise RuntimeError("tool broke")
        return ToolResult(call.call_id, f"ok {call.name} {dict(call.arguments)} dry={context.dry_run}")


ALL = frozenset(EFFECTS)
POLICIES = {
    "spv": PermissionPolicy("spv", ALL - {"write_file"}, PathScope(read=(".",)), ("git status",), False),
    "coder": PermissionPolicy("coder", ALL, PathScope(read=(".",), write=("src", "docs")), ("git status",), True),
    "release": PermissionPolicy(
        "release", ALL, PathScope(read=(".",)), (), False, gated_tools=frozenset({"ticket_update"})
    ),
}


def loop_deps(model: ScriptedModel, tools: FakeTools | None = None, limits: Limits | None = None) -> LoopDeps:
    gates = GateService(MemoryGates())
    return LoopDeps(
        model=model,
        tools=tools or FakeTools(),
        permissions=PermissionBridge(PermissionService(POLICIES)),
        gates=GateDeskBridge(gates),
        runs=MemoryRuns(),
        clock=FakeClock(),
        limits=limits or Limits(max_steps=10, token_budget=10_000, max_policy_denials=2),
    )


class MemorySpecs:
    def __init__(self, flows: dict[str, SkillFlow]) -> None:
        self._flows = flows

    def roles(self) -> dict[str, Role]:
        return {r: Role(r, f"{r} role", f"You are the {r}.") for r in ("spv", "coder", "release")}

    def skills(self) -> dict[str, Skill]:
        return {"develop-tiket": Skill("develop-tiket", "develop", "Develop the ticket.")}

    def flows(self) -> dict[str, SkillFlow]:
        return self._flows

    def shared_doc(self, name: str) -> str:
        if name != "rules":
            raise DomainError(f"no shared doc '{name}'")
        return "Shared rules."

    def preamble(self) -> str:
        return "Runtime preamble."


class MemoryEpics:
    def __init__(self) -> None:
        self.data: dict[str, Epic] = {}

    def get(self, epic_id: str) -> Epic:
        return copy.deepcopy(self.data[epic_id])

    def exists(self, epic_id: str) -> bool:
        return epic_id in self.data

    def save(self, epic: Epic) -> None:
        epic.pull_events()
        self.data[epic.epic_id] = copy.deepcopy(epic)

    def all(self) -> list[Epic]:
        return [copy.deepcopy(e) for e in self.data.values()]


class MemoryTickets:
    def __init__(self) -> None:
        self.tickets = {"GH-1": TicketData("GH-1", "Fix login", "Login fails.", "in_progress")}
        self.updates: list[tuple[str, str, bool]] = []

    def fetch(self, ticket_id: str) -> TicketData:
        return self.tickets[ticket_id]

    def set_status(self, ticket_id: str, status: str, note: str, dry_run: bool) -> str:
        self.updates.append((ticket_id, status, dry_run))
        return "ok"


class MemoryDocs:
    def __init__(self) -> None:
        self.published: dict[tuple[str, str], str] = {}

    def publish(self, ticket_id: str, name: str, content: str, dry_run: bool) -> str:
        self.published[(ticket_id, name)] = content
        return f"docs/tickets/{ticket_id}/{name}.md"


class SeqIds:
    def __init__(self) -> None:
        self.n = 0

    def new_run_id(self, ticket_id: str, role: str) -> str:
        self.n += 1
        return f"{ticket_id}-{role}-{self.n}"


DEVELOP = SkillFlow(
    "develop-tiket",
    "develop-tiket",
    (
        FlowStep("spv", "plan the work", "rencana", shared_docs=("rules",)),
        FlowStep("coder", "write the code", "perubahan"),
        FlowStep("release", "open the PR", "ringkasan", next_status=TicketStatus.READY_TO_REVIEW),
    ),
    start_status=TicketStatus.IN_PROGRESS,
)


@dataclass
class World:
    model: ScriptedModel
    deps: LoopDeps
    runner: FlowRunner
    epics: MemoryEpics
    tickets: MemoryTickets
    docs: MemoryDocs
    gates: GateService


def world(script: dict[str, list[Turn]], retry_limit: int = 2) -> World:
    model = ScriptedModel(script)
    deps = loop_deps(model)
    gate_service = deps.gates.service  # type: ignore[attr-defined]
    epics, tickets, docs = MemoryEpics(), MemoryTickets(), MemoryDocs()
    runner = FlowRunner(
        MemorySpecs({"develop-tiket": DEVELOP}),
        epics,
        tickets,
        docs,
        RoleRunnerBridge(ExecuteRole(deps), ContinueRun(deps)),
        WorkflowGatesBridge(gate_service),
        SeqIds(),
        FlowSettings(dry_run=True, retry_limit=retry_limit, tools_by_role={r: tuple(ALL) for r in POLICIES}),
    )
    return World(model, deps, runner, epics, tickets, docs, gate_service)


def handoff(next_role: str | None, status: str = "ready", **extra: Any) -> tuple[str, dict[str, Any]]:
    data: dict[str, Any] = {"status": status, "summary": "done", "outputs": {"note": "content"}, "next_role": next_role}
    data.update(extra)
    return ("submit_handoff", data)
