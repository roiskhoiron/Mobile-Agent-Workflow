"""Loads and validates config/runtime.yaml. Errors name the key and say what is expected."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from agent.shared.kernel import DomainError

_TOP = {
    "version",
    "specs",
    "workspace",
    "provider",
    "pricing",
    "network",
    "limits",
    "tickets",
    "docs",
    "prompt",
    "gates",
    "roles",
    "tools",
    "flows",
}
_REQUIRED = ("specs", "workspace", "provider", "limits", "prompt", "roles", "flows")
_LIMITS = {
    "max_steps",
    "token_budget",
    "context_limit_tokens",
    "keep_recent_results",
    "max_policy_denials",
    "retry_limit",
    "max_tool_output_chars",
    "command_timeout_s",
}


class ConfigError(DomainError):
    pass


@dataclass(frozen=True)
class RuntimeConfig:
    path: Path
    repo_root: Path
    raw: dict[str, Any]

    def section(self, name: str) -> dict[str, Any]:
        value = self.raw.get(name) or {}
        if not isinstance(value, dict):
            raise ConfigError(f"{self.path}: '{name}' must be a mapping")
        return value

    def limit(self, name: str, default: int) -> int:
        return int(self.section("limits").get(name, default))

    @property
    def workspace(self) -> Path:
        return (self.repo_root / str(self.section("workspace").get("root", "."))).resolve()

    @property
    def state_dir(self) -> Path:
        return (self.workspace / str(self.section("workspace").get("state_dir", ".agent"))).resolve()


def load_config(path: Path, repo_root: Path | None = None) -> RuntimeConfig:
    if not path.is_file():
        raise ConfigError(f"config file not found: {path}")
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ConfigError(f"{path}: invalid YAML: {exc}") from exc
    if not isinstance(raw, dict):
        raise ConfigError(f"{path}: the top level must be a mapping")
    if raw.get("version") != 1:
        raise ConfigError(f"{path}: 'version' must be 1")
    unknown = set(raw) - _TOP
    if unknown:
        raise ConfigError(f"{path}: unknown top-level keys {sorted(unknown)}")
    missing = [k for k in _REQUIRED if not raw.get(k)]
    if missing:
        raise ConfigError(f"{path}: missing required sections {missing}")
    for key, value in (raw.get("limits") or {}).items():
        if key not in _LIMITS:
            raise ConfigError(f"{path}: unknown limit '{key}' (known: {sorted(_LIMITS)})")
        if not isinstance(value, int) or value < 0:
            raise ConfigError(f"{path}: limits.{key} must be a non-negative integer")
    provider = raw["provider"]
    name = str(provider.get("name") or "")
    if name not in ("anthropic", "scripted") and ":" not in name:
        raise ConfigError(f"{path}: provider.name must be 'anthropic', 'scripted' or 'package.module:AdapterClass'")
    for adapter in ("tickets", "docs"):
        if (raw.get(adapter) or {}).get("adapter", "local") != "local":
            raise ConfigError(f"{path}: {adapter}.adapter: only 'local' is implemented in 1.0")
    root = repo_root or path.resolve().parent.parent
    return RuntimeConfig(path.resolve(), root.resolve(), raw)
