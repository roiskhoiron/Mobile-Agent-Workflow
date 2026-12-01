"""Governance use cases: check a permission, open a gate, approve or reject it.

Answers are plain values (strings), so callers in other contexts never see governance domain types.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol

from agent.governance.domain.gate import Approval, Gate
from agent.governance.domain.policy import ActionRequest, Effect, PermissionPolicy


class GateRepository(Protocol):
    def save(self, gate: Gate) -> None: ...

    def get(self, gate_id: str) -> Gate: ...

    def next_gate_id(self, run_id: str) -> str: ...

    def pending(self) -> list[Gate]: ...


class PermissionService:
    """Deny by default: a role without a policy gets nothing."""

    def __init__(self, policies: Mapping[str, PermissionPolicy]) -> None:
        self.policies = dict(policies)

    def check(self, role: str, tool: str, effect: str, paths: tuple[str, ...], command: str | None) -> tuple[str, str]:
        policy = self.policies.get(role) or PermissionPolicy.deny_all(role)
        try:
            kind = Effect(effect)
        except ValueError:
            return "deny", f"unknown effect '{effect}'"
        decision = policy.evaluate(ActionRequest(role, tool, kind, paths, command))
        return decision.verdict.value, decision.reason


@dataclass(frozen=True)
class GateView:
    gate_id: str
    run_id: str
    ticket_id: str
    role: str
    reason: str
    action: str
    status: str
    approver: str = ""
    note: str = ""


def _view(gate: Gate) -> GateView:
    approval = gate.approval
    return GateView(
        gate.gate_id,
        gate.run_id,
        gate.ticket_id,
        gate.role,
        gate.reason,
        gate.action,
        gate.status.value,
        approval.approver if approval else "",
        approval.note if approval else "",
    )


class GateService:
    def __init__(self, gates: GateRepository) -> None:
        self.gates = gates

    def open_gate(self, run_id: str, ticket_id: str, role: str, reason: str, action: str) -> str:
        gate = Gate.request(self.gates.next_gate_id(run_id), run_id, ticket_id, role, reason, action)
        self.gates.save(gate)
        return gate.gate_id

    def status(self, gate_id: str) -> tuple[str, str]:
        gate = self.gates.get(gate_id)
        return gate.status.value, gate.approval.note if gate.approval else ""

    def view(self, gate_id: str) -> GateView:
        return _view(self.gates.get(gate_id))

    def pending(self) -> list[GateView]:
        return [_view(g) for g in self.gates.pending()]


class ApproveGate:
    def __init__(self, gates: GateRepository) -> None:
        self.gates = gates

    def __call__(self, gate_id: str, approver: str, note: str = "") -> GateView:
        gate = self.gates.get(gate_id)
        gate.approve(Approval(approver, True, note))
        self.gates.save(gate)
        return _view(gate)


class RejectGate:
    def __init__(self, gates: GateRepository) -> None:
        self.gates = gates

    def __call__(self, gate_id: str, approver: str, note: str = "") -> GateView:
        gate = self.gates.get(gate_id)
        gate.reject(Approval(approver, False, note))
        self.gates.save(gate)
        return _view(gate)
