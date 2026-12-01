"""Local file adapters for the ticket platform and the docs platform.

Tickets: <tickets_dir>/<ID>.md with front matter (title, status) and the ticket text as body.
Docs: <workspace>/<docs_path>/tickets/<ID>/<name>.md, the spec's default docs platform layout.
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml

from agent.shared.kernel import DomainError
from agent.workflow.application.ports import TicketData

_ID = re.compile(r"^[A-Za-z][A-Za-z0-9]*-[0-9]+$")
_NAME = re.compile(r"^[a-z0-9][a-z0-9-]*$")
STATUSES = ("todo", "in_progress", "ready_to_review", "done")


class LocalTicketPlatform:
    def __init__(self, tickets_dir: Path) -> None:
        self.root = tickets_dir

    def _path(self, ticket_id: str) -> Path:
        if not _ID.match(ticket_id):
            raise DomainError(f"invalid ticket id '{ticket_id}'")
        return self.root / f"{ticket_id}.md"

    def _read(self, ticket_id: str) -> tuple[dict[str, object], str]:
        path = self._path(ticket_id)
        if not path.is_file():
            raise DomainError(f"ticket {ticket_id} not found at {path}")
        text = path.read_text(encoding="utf-8")
        if not text.startswith("---\n") or text.find("\n---", 4) < 0:
            raise DomainError(f"{path}: needs front matter with title and status")
        end = text.find("\n---", 4)
        meta = yaml.safe_load(text[4:end]) or {}
        if not isinstance(meta, dict):
            raise DomainError(f"{path}: front matter must be a mapping")
        return meta, text[end + 4 :].lstrip("\n")

    def fetch(self, ticket_id: str) -> TicketData:
        meta, body = self._read(ticket_id)
        status = str(meta.get("status", "todo"))
        if status not in STATUSES:
            raise DomainError(f"ticket {ticket_id}: unknown status '{status}'")
        return TicketData(ticket_id, str(meta.get("title", "")), body, status)

    def set_status(self, ticket_id: str, status: str, note: str, dry_run: bool) -> str:
        if status not in STATUSES or status == "done":
            raise DomainError(f"agents cannot move a ticket to '{status}'")
        meta, body = self._read(ticket_id)
        old = meta.get("status")
        if dry_run:
            return f"DRY-RUN: would move {ticket_id} from {old} to {status}"
        meta["status"] = status
        body = body.rstrip("\n") + f"\n\n> status {old} -> {status}: {note.strip()}\n"
        front = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True)
        self._path(ticket_id).write_text(f"---\n{front}---\n{body}", encoding="utf-8")
        return f"moved {ticket_id} from {old} to {status}"


class LocalDocsPlatform:
    def __init__(self, workspace: Path, docs_path: str) -> None:
        self.workspace = workspace.resolve()
        self.docs_path = docs_path.strip("/") or "docs"

    def publish(self, ticket_id: str, name: str, content: str, dry_run: bool) -> str:
        if not _ID.match(ticket_id) or not _NAME.match(name):
            raise DomainError(f"invalid document '{ticket_id}/{name}'")
        relative = f"{self.docs_path}/tickets/{ticket_id}/{name}.md"
        target = (self.workspace / relative).resolve()
        if self.workspace not in target.parents:
            raise DomainError(f"document path escapes the workspace: {relative}")
        if dry_run:
            return f"DRY-RUN: would write {relative} ({len(content)} chars)"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return relative
