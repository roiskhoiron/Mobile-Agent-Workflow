"""File-based GateRepository. Gate events live in the run's event log; gate ids are '<run_id>.gate<n>'."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from agent.governance.domain.events import GOVERNANCE_EVENTS, GateRequested
from agent.governance.domain.gate import Gate, GateStatus
from agent.shared.eventlog import EventLog, decode
from agent.shared.kernel import DomainError, DomainEvent


class FileGateRepository:
    def __init__(self, state_dir: Path) -> None:
        self.root = state_dir / "runs"

    @staticmethod
    def run_of(gate_id: str) -> str:
        run_id, sep, _ = gate_id.rpartition(".gate")
        if not sep or not run_id or "/" in run_id or run_id.startswith("."):
            raise DomainError(f"'{gate_id}' is not a gate id (expected <run_id>.gate<n>)")
        return run_id

    def _log(self, run_id: str) -> EventLog:
        return EventLog(self.root / run_id / "events.jsonl")

    def _events(self, run_id: str) -> list[DomainEvent]:
        return decode(self._log(run_id).read(), GOVERNANCE_EVENTS)

    def save(self, gate: Gate) -> None:
        self._log(gate.run_id).append(gate.pull_events(), datetime.now(UTC).isoformat(timespec="milliseconds"))

    def get(self, gate_id: str) -> Gate:
        events = [e for e in self._events(self.run_of(gate_id)) if getattr(e, "gate_id", None) == gate_id]
        if not events:
            raise DomainError(f"no gate '{gate_id}'")
        return Gate.replay(events)

    def next_gate_id(self, run_id: str) -> str:
        count = sum(1 for e in self._events(run_id) if isinstance(e, GateRequested))
        return f"{run_id}.gate{count + 1}"

    def pending(self) -> list[Gate]:
        gates: list[Gate] = []
        if not self.root.exists():
            return gates
        for run_dir in sorted(self.root.iterdir()):
            for event in self._events(run_dir.name):
                if isinstance(event, GateRequested):
                    gate = self.get(event.gate_id)
                    if gate.status is GateStatus.PENDING:
                        gates.append(gate)
        return gates
