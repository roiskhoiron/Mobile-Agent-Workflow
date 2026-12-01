"""Permission policy: deny by default, per role.

The policy decides on an `ActionRequest` (what a tool is about to do), not on a tool call,
so governance does not depend on the execution context.
"""

from __future__ import annotations

import posixpath
import shlex
from dataclasses import dataclass, field
from enum import StrEnum

from agent.shared.kernel import DomainError


class Effect(StrEnum):
    READ = "read"
    WRITE = "write"
    COMMAND = "command"
    TICKET_READ = "ticket_read"
    TICKET_WRITE = "ticket_write"
    HANDOFF = "handoff"


WRITE_EFFECTS = frozenset({Effect.WRITE, Effect.TICKET_WRITE})


class Verdict(StrEnum):
    ALLOW = "allow"
    DENY = "deny"
    NEEDS_APPROVAL = "needs_approval"


@dataclass(frozen=True)
class Decision:
    verdict: Verdict
    reason: str

    @property
    def allowed(self) -> bool:
        return self.verdict is Verdict.ALLOW


@dataclass(frozen=True)
class ActionRequest:
    role: str
    tool: str
    effect: Effect
    paths: tuple[str, ...] = ()
    command: str | None = None


def normalize_relative(path: str) -> str | None:
    """Workspace-relative POSIX path, or None if it is absolute or escapes the workspace."""
    if not path or path.startswith(("/", "\\", "~")) or (len(path) > 1 and path[1] == ":"):
        return None
    norm = posixpath.normpath(path.replace("\\", "/"))
    if norm == ".." or norm.startswith("../"):
        return None
    return norm


@dataclass(frozen=True)
class PathScope:
    """Workspace-relative prefixes a role may read and write. '.' means the whole workspace."""

    read: tuple[str, ...] = (".",)
    write: tuple[str, ...] = ()
    never_write: tuple[str, ...] = (".git", ".agent")  # runtime state and git internals, whatever `write` says

    def __post_init__(self) -> None:
        for prefix in (*self.read, *self.write):
            if normalize_relative(prefix) is None:
                raise DomainError(f"path scope '{prefix}' must be relative and stay inside the workspace")

    @staticmethod
    def _within(path: str, prefixes: tuple[str, ...]) -> bool:
        norm = normalize_relative(path)
        if norm is None:
            return False
        for prefix in prefixes:
            p = normalize_relative(prefix)
            if p == "." or norm == p or norm.startswith(f"{p}/"):
                return True
        return False

    def allows_read(self, path: str) -> bool:
        return self._within(path, self.read)

    def allows_write(self, path: str) -> bool:
        return self._within(path, self.write) and not self._within(path, self.never_write)


_SHELL_META = set(";&|`$<>()\n\\")
# Options that make an otherwise read-only command write files, run programs or leave the repository.
_UNSAFE_OPTIONS = (
    "--output",
    "--ext-diff",
    "--exec",
    "--upload-pack",
    "--receive-pack",
    "--no-index",
    "--git-dir",
    "--work-tree",
    "--config-env",
)


def _unsafe_argument(word: str) -> bool:
    if word.startswith(("/", "~")) or ".." in word.split("/") or ".." in word.split("="):
        return True
    return word.startswith(_UNSAFE_OPTIONS) or "=/" in word or "=~" in word


@dataclass(frozen=True)
class PermissionPolicy:
    role: str
    allowed_tools: frozenset[str] = frozenset()
    scope: PathScope = field(default_factory=lambda: PathScope(read=(), write=()))
    command_allowlist: tuple[str, ...] = ()
    write_requires_approval: bool = True
    gated_tools: frozenset[str] = frozenset()
    gated_commands: tuple[str, ...] = ()  # allowed only after a human approves (e.g. git push)

    @classmethod
    def deny_all(cls, role: str) -> PermissionPolicy:
        return cls(role)

    @staticmethod
    def _matches(command: str, entries: tuple[str, ...]) -> bool:
        if not command.strip() or _SHELL_META & set(command):
            return False
        try:
            words = shlex.split(command)
        except ValueError:
            return False
        for entry in entries:
            allowed = shlex.split(entry)
            if allowed and words[: len(allowed)] == allowed:
                return not any(_unsafe_argument(w) for w in words[len(allowed) :])
        return False

    def command_allowed(self, command: str) -> bool:
        return self._matches(command, self.command_allowlist)

    def evaluate(self, request: ActionRequest) -> Decision:
        if request.role != self.role:
            return Decision(Verdict.DENY, f"policy for '{self.role}' cannot judge role '{request.role}'")
        if request.tool not in self.allowed_tools:
            return Decision(Verdict.DENY, f"tool '{request.tool}' is not allowed for role '{self.role}'")
        for path in request.paths:
            if request.effect is Effect.WRITE:
                if not self.scope.allows_write(path):
                    return Decision(Verdict.DENY, f"write outside the role's path scope: '{path}'")
            elif not self.scope.allows_read(path):
                return Decision(Verdict.DENY, f"read outside the role's path scope: '{path}'")
        if request.effect is Effect.COMMAND:
            command = request.command or ""
            if self._matches(command, self.gated_commands):
                return Decision(Verdict.NEEDS_APPROVAL, f"command needs human approval: '{command}'")
            if not self.command_allowed(command):
                return Decision(Verdict.DENY, f"command not on the allowlist: '{request.command}'")
        if request.tool in self.gated_tools or (request.effect in WRITE_EFFECTS and self.write_requires_approval):
            return Decision(Verdict.NEEDS_APPROVAL, f"'{request.tool}' needs human approval")
        return Decision(Verdict.ALLOW, "allowed by policy")
