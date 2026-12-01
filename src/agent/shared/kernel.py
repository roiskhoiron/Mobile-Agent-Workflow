"""Shared kernel: the few building blocks every bounded context agrees on."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


class DomainError(Exception):
    """An invariant was violated. The message says which one, in plain words."""


@dataclass(frozen=True)
class DomainEvent:
    """Something that happened. Events are facts: immutable and named in the past tense."""

    occurred_at: str = field(default="", kw_only=True)

    @property
    def name(self) -> str:
        return type(self).__name__

    def payload(self) -> dict[str, Any]:
        """Event data without the timestamp, for the event log."""
        data = {k: v for k, v in self.__dict__.items() if k != "occurred_at"}
        return data
