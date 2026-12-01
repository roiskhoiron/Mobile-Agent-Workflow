"""Append-only event log: one JSON object per line, never rewritten.

Shared by the run, gate and observability adapters. Domain code never imports this module.
Record shape: {"seq": n, "type": "<EventName>", "at": "<iso time>", "data": {...}}
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agent.shared.kernel import DomainError, DomainEvent


@dataclass(frozen=True)
class EventRecord:
    seq: int
    type: str
    at: str
    data: dict[str, Any]


class EventLog:
    def __init__(self, path: Path) -> None:
        self.path = path

    def read(self) -> list[EventRecord]:
        if not self.path.exists():
            return []
        lines = [line for line in self.path.read_text(encoding="utf-8").splitlines() if line.strip()]
        records: list[EventRecord] = []
        for number, line in enumerate(lines, 1):
            try:
                raw = json.loads(line)
                records.append(EventRecord(int(raw["seq"]), str(raw["type"]), str(raw["at"]), dict(raw["data"])))
            except (ValueError, KeyError, TypeError) as exc:
                if number == len(lines):
                    break  # a torn last line from a crash mid-write: ignore it, that step runs again
                raise DomainError(f"corrupt event log {self.path} line {number}: {exc}") from exc
        return records

    def append(self, events: list[DomainEvent], at: str) -> None:
        if not events:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        seq = len(self.read())
        with self.path.open("a", encoding="utf-8") as handle:
            for event in events:
                seq += 1
                record = {"seq": seq, "type": event.name, "at": event.occurred_at or at, "data": event.payload()}
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
            handle.flush()
            os.fsync(handle.fileno())


def decode(records: list[EventRecord], known: tuple[type[DomainEvent], ...]) -> list[DomainEvent]:
    """Rebuild the events this context understands; other contexts' events are skipped."""
    by_name = {cls.__name__: cls for cls in known}
    events: list[DomainEvent] = []
    for record in records:
        cls = by_name.get(record.type)
        if cls is not None:
            events.append(cls(**record.data, occurred_at=record.at))
    return events
