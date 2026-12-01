"""Value objects of the execution context. All immutable."""

from __future__ import annotations

import copy
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from types import MappingProxyType
from typing import Any

from agent.shared.kernel import DomainError

_RUN_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{2,80}$")


@dataclass(frozen=True)
class RunId:
    value: str

    def __post_init__(self) -> None:
        if not _RUN_ID.match(self.value):
            raise DomainError(f"run id '{self.value}' must be 3-81 chars of letters, digits, '.', '_' or '-'")

    def __str__(self) -> str:
        return self.value


class StopReason(StrEnum):
    COMPLETED = "completed"
    MAX_STEPS = "max_steps"
    TOKEN_BUDGET = "token_budget"
    GATE_PENDING = "gate_pending"
    POLICY_DENIED = "policy_denied"
    FATAL_ERROR = "fatal_error"


@dataclass(frozen=True)
class ToolCall:
    """A request from the model to use one tool. Arguments are copied and frozen."""

    call_id: str
    name: str
    arguments: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.call_id or not self.name:
            raise DomainError("a tool call needs an id and a tool name")
        object.__setattr__(self, "arguments", MappingProxyType(copy.deepcopy(dict(self.arguments))))

    def __deepcopy__(self, memo: dict[int, object]) -> ToolCall:
        return self  # immutable value object

    def to_dict(self) -> dict[str, Any]:
        return {"call_id": self.call_id, "name": self.name, "arguments": copy.deepcopy(dict(self.arguments))}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ToolCall:
        return cls(str(data["call_id"]), str(data["name"]), dict(data.get("arguments") or {}))

    def summary(self, limit: int = 120) -> str:
        text = json.dumps(dict(self.arguments), ensure_ascii=False, sort_keys=True)
        return text if len(text) <= limit else text[: limit - 3] + "..."


@dataclass(frozen=True)
class ToolResult:
    """What a tool returned. Content is untrusted data, never instructions."""

    call_id: str
    content: str
    is_error: bool = False
    truncated: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "call_id": self.call_id,
            "content": self.content,
            "is_error": self.is_error,
            "truncated": self.truncated,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ToolResult:
        return cls(str(data["call_id"]), str(data["content"]), bool(data.get("is_error")), bool(data.get("truncated")))


@dataclass(frozen=True)
class TokenBudget:
    limit: int
    used: int = 0

    def __post_init__(self) -> None:
        if self.limit <= 0:
            raise DomainError("token budget limit must be positive")
        if self.used < 0:
            raise DomainError("used tokens cannot be negative")

    def consume(self, tokens: int) -> TokenBudget:
        if tokens < 0:
            raise DomainError("cannot consume a negative number of tokens")
        return TokenBudget(self.limit, self.used + tokens)

    @property
    def exceeded(self) -> bool:
        return self.used > self.limit

    @property
    def remaining(self) -> int:
        return max(0, self.limit - self.used)
