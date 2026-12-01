"""A ModelPort that plays back a script file. Used by evals, demos and dry runs without a provider.

Script (YAML or JSON):
    roles:
      <role>:
        - text: "what the model says"
          tool_calls: [{name: read_file, input: {path: README.md}}]
          usage: {input: 1200, output: 150}
The n-th turn of a role is used for the n-th assistant message in that role's conversation, so the
adapter is stateless: a resumed run gets exactly the turn it would have got without the interruption.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from agent.execution.application.ports import ModelError, ModelReply, ModelRequest
from agent.execution.domain.values import ToolCall


class ScriptedModelAdapter:
    def __init__(self, script: dict[str, Any]) -> None:
        roles = script.get("roles")
        if not isinstance(roles, dict):
            raise ModelError("a model script needs a 'roles' mapping of role -> list of turns")
        self.roles: dict[str, list[dict[str, Any]]] = {str(k): list(v or []) for k, v in roles.items()}

    @classmethod
    def from_file(cls, path: Path) -> ScriptedModelAdapter:
        if not path.is_file():
            raise ModelError(f"model script not found: {path}")
        return cls(yaml.safe_load(path.read_text(encoding="utf-8")) or {})

    def complete(self, request: ModelRequest) -> ModelReply:
        index = sum(1 for m in request.messages if m["role"] == "assistant")
        turns = self.roles.get(request.role, [])
        if index >= len(turns):
            text = f"(script for role '{request.role}' has no turn {index + 1})"
            return ModelReply(text, (), [{"type": "text", "text": text}], 0, 0)
        turn = turns[index]
        if turn.get("crash"):  # evals: simulate the process dying mid-run (not a model error)
            raise RuntimeError("simulated crash (scripted turn)")
        if turn.get("error"):
            raise ModelError(str(turn["error"]), transient=bool(turn.get("transient")))
        calls = tuple(
            ToolCall(f"{request.role}-{index + 1}-{i + 1}", str(c["name"]), dict(c.get("input") or {}))
            for i, c in enumerate(turn.get("tool_calls") or [])
        )
        text = str(turn.get("text") or "")
        content: list[dict[str, Any]] = [{"type": "text", "text": text}] if text else []
        content += [{"type": "tool_use", "id": c.call_id, "name": c.name, "input": dict(c.arguments)} for c in calls]
        usage = turn.get("usage") or {}
        return ModelReply(text, calls, content, int(usage.get("input", 0)), int(usage.get("output", 0)))
