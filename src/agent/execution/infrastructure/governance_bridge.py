"""Adapters from execution's ports to the governance application (context boundary, no domain imports)."""

from __future__ import annotations

from agent.execution.application.ports import PermissionAnswer, ToolEffect
from agent.governance.application.services import GateService, PermissionService


class PermissionBridge:
    def __init__(self, service: PermissionService) -> None:
        self.service = service

    def check(self, role: str, tool: str, effect: ToolEffect) -> PermissionAnswer:
        verdict, reason = self.service.check(role, tool, effect.effect, effect.paths, effect.command)
        return PermissionAnswer(verdict, reason)


class GateDeskBridge:
    def __init__(self, service: GateService) -> None:
        self.service = service

    def open_gate(self, run_id: str, ticket_id: str, role: str, reason: str, action: str) -> str:
        return self.service.open_gate(run_id, ticket_id, role, reason, action)

    def status(self, gate_id: str) -> tuple[str, str]:
        return self.service.status(gate_id)
