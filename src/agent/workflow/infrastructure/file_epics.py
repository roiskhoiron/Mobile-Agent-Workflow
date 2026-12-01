"""File-based EpicRepository: one JSON snapshot per epic under .agent/epics/ (written atomically)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from agent.shared.kernel import DomainError
from agent.workflow.domain.model import Epic, Handoff, HandoffStatus, Ticket, TicketId, TicketStatus


def _handoff_to(h: Handoff) -> dict[str, Any]:
    return {
        "ticket_id": str(h.ticket_id),
        "from_role": h.from_role,
        "kind": h.kind,
        "status": h.status.value,
        "summary": h.summary,
        "inputs": list(h.inputs),
        "outputs": dict(h.outputs),
        "next_role": h.next_role,
        "questions": list(h.questions),
    }


def _handoff_from(d: dict[str, Any]) -> Handoff:
    return Handoff(
        TicketId(d["ticket_id"]),
        d["from_role"],
        d["kind"],
        HandoffStatus(d["status"]),
        d["summary"],
        tuple(d.get("inputs") or ()),
        dict(d.get("outputs") or {}),
        d.get("next_role"),
        tuple(d.get("questions") or ()),
    )


class FileEpicRepository:
    def __init__(self, state_dir: Path) -> None:
        self.root = state_dir / "epics"

    def _path(self, epic_id: str) -> Path:
        if "/" in epic_id or epic_id.startswith("."):
            raise DomainError(f"invalid epic id '{epic_id}'")
        return self.root / f"{epic_id}.json"

    def exists(self, epic_id: str) -> bool:
        return self._path(epic_id).exists()

    def save(self, epic: Epic) -> None:
        epic.pull_events()  # HandoffProduced is reflected in the snapshot; runs keep the event log
        data = {
            "epic_id": epic.epic_id,
            "flow": epic.flow,
            "tickets": [
                {
                    "ticket_id": str(t.ticket_id),
                    "title": t.title,
                    "status": t.status.value,
                    "position": t.position,
                    "pending_gate": t.pending_gate,
                    "active_run": t.active_run,
                    "attempts": t.attempts,
                    "human_notes": t.human_notes,
                    "handoffs": [_handoff_to(h) for h in t.handoffs],
                }
                for t in epic.tickets.values()
            ],
        }
        path = self._path(epic.epic_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)

    def get(self, epic_id: str) -> Epic:
        path = self._path(epic_id)
        if not path.exists():
            raise DomainError(f"no epic '{epic_id}'")
        data = json.loads(path.read_text(encoding="utf-8"))
        epic = Epic(data["epic_id"], data["flow"])
        for t in data["tickets"]:
            epic.tickets[t["ticket_id"]] = Ticket(
                TicketId(t["ticket_id"]),
                t["title"],
                TicketStatus(t["status"]),
                t["position"],
                t.get("pending_gate"),
                t.get("active_run"),
                [_handoff_from(h) for h in t.get("handoffs", [])],
                t.get("attempts", 0),
                list(t.get("human_notes", [])),
            )
        return epic

    def all(self) -> list[Epic]:
        if not self.root.exists():
            return []
        return [self.get(p.stem) for p in sorted(self.root.glob("*.json"))]
