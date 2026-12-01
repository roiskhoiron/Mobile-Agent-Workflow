"""Builds PermissionPolicy objects from the `roles` section of config/runtime.yaml."""

from __future__ import annotations

from typing import Any

from agent.governance.domain.policy import PathScope, PermissionPolicy
from agent.shared.kernel import DomainError

_KEYS = {"tools", "read", "write", "write_requires_approval", "gated_tools", "commands", "gated_commands"}


def load_policies(roles: dict[str, Any]) -> dict[str, PermissionPolicy]:
    policies: dict[str, PermissionPolicy] = {}
    for role, raw in (roles or {}).items():
        if not isinstance(raw, dict):
            raise DomainError(f"config roles.{role} must be a mapping")
        unknown = set(raw) - _KEYS
        if unknown:
            raise DomainError(f"config roles.{role}: unknown keys {sorted(unknown)} (allowed: {sorted(_KEYS)})")
        tools = frozenset(str(t) for t in raw.get("tools") or [])
        gated = frozenset(str(t) for t in raw.get("gated_tools") or [])
        if not gated <= tools:
            raise DomainError(f"config roles.{role}: gated_tools {sorted(gated - tools)} are not in tools")
        policies[role] = PermissionPolicy(
            role=role,
            allowed_tools=tools,
            scope=PathScope(read=tuple(raw.get("read") or ()), write=tuple(raw.get("write") or ())),
            command_allowlist=tuple(str(c) for c in raw.get("commands") or ()),
            write_requires_approval=bool(raw.get("write_requires_approval", True)),
            gated_tools=gated,
            gated_commands=tuple(str(c) for c in raw.get("gated_commands") or ()),
        )
    return policies
