"""File-based RunRepository: .agent/runs/<run_id>/events.jsonl (append-only)."""

from __future__ import annotations

import time
from datetime import UTC, datetime
from pathlib import Path

from agent.execution.domain.events import EXECUTION_EVENTS
from agent.execution.domain.run import Run
from agent.shared.eventlog import EventLog, decode
from agent.shared.kernel import DomainError


class FileRunRepository:
    def __init__(self, state_dir: Path) -> None:
        self.root = state_dir / "runs"

    def log(self, run_id: str) -> EventLog:
        if "/" in run_id or "\\" in run_id or run_id.startswith("."):
            raise DomainError(f"invalid run id '{run_id}'")
        return EventLog(self.root / run_id / "events.jsonl")

    def save(self, run: Run) -> None:
        self.log(str(run.run_id)).append(run.pull_events(), SystemClock().now())

    def get(self, run_id: str) -> Run:
        events = decode(self.log(run_id).read(), EXECUTION_EVENTS)
        if not events:
            raise DomainError(f"no run '{run_id}' under {self.root}")
        return Run.replay(events)

    def exists(self, run_id: str) -> bool:
        return self.log(run_id).path.exists()

    def run_ids(self) -> list[str]:
        if not self.root.exists():
            return []
        return sorted(p.name for p in self.root.iterdir() if (p / "events.jsonl").exists())


class SystemClock:
    def now(self) -> str:
        return datetime.now(UTC).isoformat(timespec="milliseconds")

    def monotonic_ms(self) -> int:
        return int(time.monotonic() * 1000)
