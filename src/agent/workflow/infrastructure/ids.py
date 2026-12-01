"""Run ids: readable and unique, e.g. GH-1-coder-20261201T101500-a3f9."""

from __future__ import annotations

import secrets
from datetime import UTC, datetime


class TimestampIds:
    def new_run_id(self, ticket_id: str, role: str) -> str:
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
        return f"{ticket_id}-{role}-{stamp}-{secrets.token_hex(2)}"
