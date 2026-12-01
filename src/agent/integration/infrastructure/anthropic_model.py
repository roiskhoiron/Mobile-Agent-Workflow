"""ModelPort adapter for the Anthropic Messages API (anti-corruption layer).

SDK types stay in this module: requests are built from the runtime's neutral message dicts, and the
assistant's content blocks come back as plain dicts that only this adapter reads again.
Transient errors (408, 409, 429, 5xx, connection, timeout) are retried with exponential backoff;
everything else fails at once.
"""

from __future__ import annotations

import os
import random
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import urlparse

from agent.execution.application.ports import ModelError, ModelReply, ModelRequest
from agent.execution.domain.values import ToolCall

FALLBACK_BETA = "server-side-fallback-2026-07-01"


def _is_transient(exc: Exception) -> bool:
    import anthropic

    if isinstance(exc, anthropic.APIConnectionError):  # includes APITimeoutError
        return True
    if isinstance(exc, anthropic.APIStatusError):
        return exc.status_code in (408, 409, 429) or exc.status_code >= 500
    return False


class AnthropicModelAdapter:
    def __init__(
        self,
        model: str,
        max_tokens: int = 16000,
        effort: str = "",
        timeout_s: float = 300,
        max_retries: int = 3,
        base_url: str = "https://api.anthropic.com",
        api_key_env: str = "ANTHROPIC_API_KEY",
        fallbacks: str = "",
        network_allowlist: tuple[str, ...] = (),
        client: Any | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        host = urlparse(base_url).hostname or ""
        if host not in network_allowlist:
            raise ModelError(f"model host '{host}' is not in network.allowlist {list(network_allowlist)}")
        self.model = model
        self.max_tokens = max_tokens
        self.effort = effort
        self.max_retries = max_retries
        if fallbacks not in ("", "default"):
            raise ModelError("provider.fallbacks must be 'default' (server-side refusal fallback) or empty")
        self.fallbacks = fallbacks == "default"
        self.sleep = sleep
        if client is None:
            api_key = os.environ.get(api_key_env, "")
            if not api_key:
                raise ModelError(f"set the {api_key_env} environment variable (secrets come from the environment only)")
            try:
                import anthropic
            except ImportError as exc:
                raise ModelError("install the provider SDK: pip install 'mobiledev-agent[anthropic]'") from exc
            client = anthropic.Anthropic(api_key=api_key, base_url=base_url, timeout=timeout_s, max_retries=0)
        self.client = client

    def complete(self, request: ModelRequest) -> ModelReply:
        params: dict[str, Any] = {
            "model": self.model,
            "max_tokens": self.max_tokens,
            "system": request.system,
            "messages": [self._message(m) for m in request.messages],
            "tools": [
                {"name": t.name, "description": t.description, "input_schema": t.input_schema} for t in request.tools
            ],
        }
        if self.effort:
            params["output_config"] = {"effort": self.effort}
        response = self._send(params)
        content = [block.model_dump(mode="json", exclude_unset=True) for block in response.content]
        text = "".join(b.get("text", "") for b in content if b.get("type") == "text")
        calls = tuple(
            ToolCall(b["id"], b["name"], dict(b.get("input") or {})) for b in content if b.get("type") == "tool_use"
        )
        usage = response.usage
        input_tokens = (
            int(usage.input_tokens or 0)
            + int(getattr(usage, "cache_creation_input_tokens", 0) or 0)
            + int(getattr(usage, "cache_read_input_tokens", 0) or 0)
        )
        return ModelReply(text, calls, content, input_tokens, int(usage.output_tokens or 0), str(response.stop_reason))

    def _send(self, params: dict[str, Any]) -> Any:
        attempt = 0
        while True:
            try:
                if self.fallbacks:
                    return self.client.beta.messages.create(**params, betas=[FALLBACK_BETA], fallbacks="default")
                return self.client.messages.create(**params)
            except Exception as exc:
                if not _is_transient(exc):
                    raise ModelError(f"{type(exc).__name__}: {exc}", transient=False) from exc
                if attempt >= self.max_retries:
                    raise ModelError(f"gave up after {attempt + 1} attempts: {type(exc).__name__}", True) from exc
                self.sleep(min(30.0, 2**attempt) + random.uniform(0, 0.5))
                attempt += 1

    @staticmethod
    def _message(message: dict[str, Any]) -> dict[str, Any]:
        """Neutral runtime message -> Messages API message. Assistant content is passed back unchanged."""
        role = message["role"]
        if role == "assistant":
            return {"role": "assistant", "content": message["content"]}
        blocks: list[dict[str, Any]] = []
        for block in message["content"]:
            if block["type"] == "text":
                blocks.append({"type": "text", "text": block["text"]})
            elif block["type"] == "tool_result":
                blocks.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": block["tool_use_id"],
                        "content": block["content"],
                        "is_error": bool(block.get("is_error")),
                    }
                )
            else:
                raise ModelError(f"cannot send a '{block['type']}' block to the Messages API")
        return {"role": "user", "content": blocks}
