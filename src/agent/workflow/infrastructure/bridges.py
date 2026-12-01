"""Adapters from workflow's ports to the execution and governance applications (no domain imports)."""

from __future__ import annotations

from agent.execution.application.agent_loop import ContinueRun, ExecuteRole, RoleAssignment
from agent.execution.application.ports import RunOutcome
from agent.governance.application.services import GateService
from agent.workflow.application.ports import RoleResult, RoleTask


def _result(outcome: RunOutcome) -> RoleResult:
    return RoleResult(
        outcome.run_id,
        outcome.status,
        outcome.stop_reason,
        outcome.summary,
        outcome.gate_id,
        outcome.handoff,
        outcome.tokens_used,
        outcome.steps,
    )


class RoleRunnerBridge:
    def __init__(self, execute: ExecuteRole, cont: ContinueRun) -> None:
        self.execute = execute
        self.cont = cont

    def start(self, task: RoleTask) -> RoleResult:
        return _result(
            self.execute(
                RoleAssignment(
                    task.run_id,
                    task.ticket_id,
                    task.role,
                    task.flow,
                    task.flow_step,
                    task.system_prompt,
                    task.brief,
                    task.tools,
                    task.dry_run,
                )
            )
        )

    def resume(self, run_id: str) -> RoleResult:
        return _result(self.cont(run_id))

    def status(self, run_id: str) -> RoleResult:
        return _result(self.cont.status(run_id))


class WorkflowGatesBridge:
    def __init__(self, service: GateService) -> None:
        self.service = service

    def open_gate(self, run_id: str, ticket_id: str, role: str, reason: str, action: str) -> str:
        return self.service.open_gate(run_id, ticket_id, role, reason, action)

    def status(self, gate_id: str) -> tuple[str, str]:
        return self.service.status(gate_id)
