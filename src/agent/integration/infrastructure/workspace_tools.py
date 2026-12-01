"""The runtime's tools. Each has a name, a description, a JSON schema and an executor.

Every input is validated against its schema before the policy sees it. Paths are workspace-relative;
anything that resolves outside the workspace (`..`, absolute paths, symlinks) is refused, and `.git` and
`.agent` are never writable. Output is redacted and truncated, and says so.
"""

from __future__ import annotations

import re
import shlex
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError

from agent.execution.application.ports import ToolContext, ToolEffect, ToolSpec
from agent.execution.domain.values import ToolCall, ToolResult
from agent.integration.infrastructure.local_platforms import LocalTicketPlatform
from agent.integration.infrastructure.security import Redactor, scrubbed_env

_PATH = {"type": "string", "minLength": 1, "maxLength": 512}


@dataclass(frozen=True)
class ToolDef:
    description: str
    schema: dict[str, Any]
    effect: str


def _obj(props: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {"type": "object", "properties": props, "required": required, "additionalProperties": False}


TOOLS: dict[str, ToolDef] = {
    "read_file": ToolDef(
        "Read a UTF-8 text file in the workspace. Large files are truncated.",
        _obj({"path": _PATH}, ["path"]),
        "read",
    ),
    "list_dir": ToolDef(
        "List the entries of a workspace directory (directories end with '/').",
        _obj({"path": _PATH}, ["path"]),
        "read",
    ),
    "search_text": ToolDef(
        "Search text files under a workspace path for a regular expression. Returns path:line: text.",
        _obj(
            {
                "pattern": {"type": "string", "minLength": 1, "maxLength": 200},
                "path": _PATH,
                "max_results": {"type": "integer", "minimum": 1, "maximum": 200},
            },
            ["pattern", "path"],
        ),
        "read",
    ),
    "write_file": ToolDef(
        "Create or overwrite a workspace file with the given content. In dry-run nothing is written.",
        _obj({"path": _PATH, "content": {"type": "string", "maxLength": 500_000}}, ["path", "content"]),
        "write",
    ),
    "run_command": ToolDef(
        "Run one allowlisted command in the workspace (no shell: no pipes, ';', '&&' or redirects).",
        _obj({"command": {"type": "string", "minLength": 1, "maxLength": 500}}, ["command"]),
        "command",
    ),
    "ticket_read": ToolDef(
        "Read a ticket (title, status, text) from the ticket platform.",
        _obj({"ticket_id": {"type": "string", "pattern": "^[A-Za-z][A-Za-z0-9]*-[0-9]+$"}}, ["ticket_id"]),
        "ticket_read",
    ),
    "ticket_update": ToolDef(
        "Move a ticket on the board. Agents can never move a ticket to Done.",
        _obj(
            {
                "ticket_id": {"type": "string", "pattern": "^[A-Za-z][A-Za-z0-9]*-[0-9]+$"},
                "status": {"enum": ["todo", "in_progress", "ready_to_review"]},
                "comment": {"type": "string", "maxLength": 4000},
            },
            ["ticket_id", "status", "comment"],
        ),
        "ticket_write",
    ),
    "submit_handoff": ToolDef(
        "Finish your step: hand off to the next role. Call exactly once, at the end.",
        _obj(
            {
                "status": {"enum": ["ready", "needs_answer", "cannot"]},
                "summary": {"type": "string", "minLength": 1, "maxLength": 4000},
                "outputs": {"type": "object", "additionalProperties": {"type": "string", "maxLength": 100_000}},
                "inputs": {"type": "array", "items": {"type": "string"}},
                "next_role": {"type": ["string", "null"]},
                "questions": {"type": "array", "items": {"type": "string"}},
            },
            ["status", "summary"],
        ),
        "handoff",
    ),
}

_VALIDATORS = {name: Draft202012Validator(d.schema) for name, d in TOOLS.items()}
_NEVER_WRITE = {".git", ".agent"}
_SKIP_DIRS = {".git", ".agent", "node_modules", "build", ".gradle", "DerivedData", "__pycache__"}


class WorkspaceTools:
    def __init__(
        self,
        workspace: Path,
        tickets: LocalTicketPlatform,
        max_output_chars: int = 20_000,
        command_timeout_s: int = 120,
        readonly_commands: tuple[str, ...] = (),
        redactor: Redactor | None = None,
    ) -> None:
        self.root = workspace.resolve()
        self.tickets = tickets
        self.max_output = max_output_chars
        self.timeout = command_timeout_s
        self.readonly = tuple(shlex.split(c) for c in readonly_commands)
        self.redact = redactor or Redactor()
        self._run: dict[str, Callable[[dict[str, Any], ToolContext], str]] = {
            "read_file": self._read_file,
            "list_dir": self._list_dir,
            "search_text": self._search_text,
            "write_file": self._write_file,
            "run_command": self._run_command,
            "ticket_read": self._ticket_read,
            "ticket_update": self._ticket_update,
            "submit_handoff": self._submit_handoff,
        }

    # ---- ToolPort ----------------------------------------------------------------------------------
    def specs(self, names: tuple[str, ...]) -> list[ToolSpec]:
        return [ToolSpec(n, TOOLS[n].description, TOOLS[n].schema) for n in names if n in TOOLS]

    def describe(self, call: ToolCall) -> ToolEffect:
        if call.name not in TOOLS:
            raise ValueError(f"unknown tool '{call.name}'")
        args = dict(call.arguments)
        try:
            _VALIDATORS[call.name].validate(args)
        except ValidationError as exc:
            where = "/".join(str(p) for p in exc.absolute_path) or "input"
            raise ValueError(f"invalid input for {call.name} at {where}: {exc.message}") from None
        path = args.get("path")
        return ToolEffect(TOOLS[call.name].effect, (str(path),) if path else (), args.get("command"))

    def execute(self, call: ToolCall, context: ToolContext) -> ToolResult:
        self.describe(call)  # never execute unvalidated input
        text = self.redact(self._run[call.name](dict(call.arguments), context))
        if len(text) > self.max_output:
            note = f"\n[output truncated: showing the first {self.max_output} of {len(text)} characters]"
            return ToolResult(call.call_id, text[: self.max_output] + note, truncated=True)
        return ToolResult(call.call_id, text)

    # ---- helpers -----------------------------------------------------------------------------------
    def _resolve(self, relative: str, for_write: bool = False) -> Path:
        if relative.startswith(("/", "\\", "~")) or re.match(r"^[A-Za-z]:", relative):
            raise PermissionError(f"absolute paths are not allowed: {relative}")
        target = (self.root / relative).resolve()
        if target != self.root and self.root not in target.parents:
            raise PermissionError(f"path escapes the workspace: {relative}")
        parts = target.relative_to(self.root).parts
        if for_write and parts and parts[0] in _NEVER_WRITE:
            raise PermissionError(f"writes to {parts[0]}/ are never allowed")
        return target

    def _rel(self, path: Path) -> str:
        return path.relative_to(self.root).as_posix() or "."

    # ---- executors ---------------------------------------------------------------------------------
    def _read_file(self, args: dict[str, Any], _: ToolContext) -> str:
        path = self._resolve(args["path"])
        if not path.is_file():
            raise FileNotFoundError(f"not a file: {args['path']}")
        return path.read_text(encoding="utf-8", errors="replace")

    def _list_dir(self, args: dict[str, Any], _: ToolContext) -> str:
        path = self._resolve(args["path"])
        if not path.is_dir():
            raise NotADirectoryError(f"not a directory: {args['path']}")
        entries = sorted(path.iterdir(), key=lambda p: (not p.is_dir(), p.name))
        lines = [p.name + ("/" if p.is_dir() else "") for p in entries if p.name not in {".git"}]
        return "\n".join(lines[:500]) or "(empty)"

    def _search_text(self, args: dict[str, Any], _: ToolContext) -> str:
        base = self._resolve(args["path"])
        try:
            pattern = re.compile(args["pattern"])
        except re.error as exc:
            raise ValueError(f"invalid regular expression: {exc}") from None
        limit = int(args.get("max_results", 50))
        hits: list[str] = []
        files = [base] if base.is_file() else sorted(base.rglob("*"))
        for file in files:
            if len(hits) >= limit:
                break
            rel_parts = file.relative_to(self.root).parts
            if not file.is_file() or any(p in _SKIP_DIRS for p in rel_parts) or file.stat().st_size > 1_000_000:
                continue
            real = file.resolve()  # a symlink inside the workspace may point outside it: never read through it
            if real != self.root and self.root not in real.parents:
                continue
            try:
                lines = file.read_text(encoding="utf-8").splitlines()
            except (UnicodeDecodeError, OSError):
                continue
            for number, line in enumerate(lines, 1):
                if pattern.search(line):
                    hits.append(f"{self._rel(file)}:{number}: {line.strip()[:300]}")
                    if len(hits) >= limit:
                        break
        return "\n".join(hits) or "(no matches)"

    def _write_file(self, args: dict[str, Any], ctx: ToolContext) -> str:
        path = self._resolve(args["path"], for_write=True)
        state = "overwrite" if path.exists() else "create"
        if ctx.dry_run:
            return f"DRY-RUN: would {state} {self._rel(path)} ({len(args['content'])} chars). Nothing was written."
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(args["content"], encoding="utf-8")
        return f"wrote {self._rel(path)} ({len(args['content'])} chars, {state})"

    def _run_command(self, args: dict[str, Any], ctx: ToolContext) -> str:
        words = shlex.split(args["command"])
        readonly = any(words[: len(r)] == r for r in self.readonly if r)
        if ctx.dry_run and not readonly:
            return f"DRY-RUN: would run `{args['command']}`. Nothing was executed."
        try:
            proc = subprocess.run(  # noqa: S603 - no shell, allowlisted by policy before we get here
                words, cwd=self.root, capture_output=True, text=True, timeout=self.timeout, env=scrubbed_env()
            )
        except subprocess.TimeoutExpired:
            return f"ERROR: command timed out after {self.timeout}s"
        except FileNotFoundError:
            return f"ERROR: command not found: {words[0]}"
        return f"exit code {proc.returncode}\n{proc.stdout}{proc.stderr}".rstrip()

    def _ticket_read(self, args: dict[str, Any], _: ToolContext) -> str:
        t = self.tickets.fetch(args["ticket_id"])
        return f"{t.ticket_id} — {t.title}\nstatus: {t.status}\n\n{t.body}"

    def _ticket_update(self, args: dict[str, Any], ctx: ToolContext) -> str:
        return self.tickets.set_status(args["ticket_id"], args["status"], args["comment"], ctx.dry_run)

    def _submit_handoff(self, args: dict[str, Any], _: ToolContext) -> str:
        return f"handoff recorded (status={args['status']}); end your turn now with a one-line summary"
