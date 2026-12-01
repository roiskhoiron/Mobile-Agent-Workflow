"""Observability derived from the event log: one JSON line per step, and a run summary.

Nothing here is stored separately; the event log is the only source. Summaries are redacted.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agent.shared.eventlog import EventLog


@dataclass(frozen=True)
class Pricing:
    input_per_mtok: float = 0.0
    output_per_mtok: float = 0.0

    def cost(self, input_tokens: int, output_tokens: int) -> float:
        return round(input_tokens / 1e6 * self.input_per_mtok + output_tokens / 1e6 * self.output_per_mtok, 6)


def _short(text: str, limit: int = 160) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 3] + "..."


def step_records(log_path: Path, pricing: Pricing, redact: Callable[[str], str] = lambda s: s) -> list[dict[str, Any]]:
    records = EventLog(log_path).read()
    if not records:
        return []
    started = records[0].data if records[0].type == "RunStarted" else {}
    run_id, role = started.get("run_id", log_path.parent.name), started.get("role", "?")
    names: dict[str, str] = {}
    inputs: dict[str, str] = {}
    out: list[dict[str, Any]] = []
    for r in records:
        base: dict[str, Any] = {"run_id": run_id, "role": role, "seq": r.seq, "at": r.at, "event": r.type}
        d = r.data
        if r.type == "StepCompleted" and d["kind"] == "model":
            for call in d.get("tool_calls") or []:
                names[call["call_id"]] = call["name"]
                inputs[call["call_id"]] = json.dumps(call.get("arguments", {}), ensure_ascii=False)
            tools = [c["name"] for c in d.get("tool_calls") or []]
            base.update(
                step=d["index"],
                kind="model",
                tool=",".join(tools) or None,
                input_summary=None,
                output_summary=redact(_short(d.get("text") or ("calls " + ", ".join(tools) if tools else ""))),
                duration_ms=d.get("duration_ms", 0),
                input_tokens=d.get("input_tokens", 0),
                output_tokens=d.get("output_tokens", 0),
                cost_usd=pricing.cost(d.get("input_tokens", 0), d.get("output_tokens", 0)),
            )
        elif r.type == "StepCompleted":
            result = d.get("tool_result") or {}
            cid = result.get("call_id", "")
            base.update(
                step=d["index"],
                kind="tool",
                tool=names.get(cid),
                input_summary=redact(_short(inputs.get(cid, ""))),
                output_summary=redact(_short(result.get("content", ""))),
                is_error=result.get("is_error", False),
                truncated=result.get("truncated", False),
                duration_ms=d.get("duration_ms", 0),
                input_tokens=0,
                output_tokens=0,
                cost_usd=0.0,
            )
        else:
            base.update({k: v for k, v in d.items() if k not in {"system_prompt", "brief", "run_id"}})
        out.append(base)
    return out


def run_summary(records: list[dict[str, Any]]) -> dict[str, Any]:
    steps = [r for r in records if r["event"] == "StepCompleted"]
    end = next((r for r in reversed(records) if r["event"] in ("RunCompleted", "RunFailed", "RunPaused")), None)
    status = {"RunCompleted": "completed", "RunFailed": "failed", "RunPaused": "paused"}.get(
        end["event"] if end else "", "running"
    )
    return {
        "run_id": records[0]["run_id"] if records else None,
        "role": records[0]["role"] if records else None,
        "status": status,
        "stop_reason": (end or {}).get("reason")
        or ("gate_pending" if status == "paused" else None)
        or ("completed" if status == "completed" else None),
        "steps": len(steps),
        "model_turns": sum(1 for s in steps if s.get("kind") == "model"),
        "tool_calls": sum(1 for s in steps if s.get("kind") == "tool"),
        "denied": sum(1 for s in steps if str(s.get("output_summary", "")).startswith("DENIED")),
        "dry_run_writes": sum(1 for s in steps if str(s.get("output_summary", "")).startswith("DRY-RUN")),
        "input_tokens": sum(s.get("input_tokens", 0) for s in steps),
        "output_tokens": sum(s.get("output_tokens", 0) for s in steps),
        "cost_usd": round(sum(s.get("cost_usd", 0.0) for s in steps), 6),
        "duration_ms": sum(s.get("duration_ms", 0) for s in steps),
        "gates": [r["gate_id"] for r in records if r["event"] == "GateRequested"],
        "summary": (end or {}).get("summary") or (end or {}).get("detail") or "",
    }
