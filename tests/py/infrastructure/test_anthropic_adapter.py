"""The Anthropic adapter, tested offline: a fake client and the SDK's own error classes."""

from types import SimpleNamespace
from typing import Any

import pytest

anthropic = pytest.importorskip("anthropic")
httpx = pytest.importorskip("httpx2")

from agent.execution.application.ports import ModelError, ModelRequest, ToolSpec  # noqa: E402
from agent.integration.infrastructure.anthropic_model import AnthropicModelAdapter  # noqa: E402

REQ = httpx.Request("POST", "https://api.anthropic.com/v1/messages")


def status_error(code: int) -> Exception:
    return anthropic.Anthropic(api_key="x")._make_status_error(
        "err", body=None, response=httpx.Response(code, request=REQ)
    )


class Block(SimpleNamespace):
    def model_dump(self, **_: Any) -> dict[str, Any]:
        return dict(self.__dict__)


class FakeClient:
    def __init__(self, outcomes: list[Any]) -> None:
        self.outcomes = outcomes
        self.calls: list[dict[str, Any]] = []
        self.messages = self
        self.beta = SimpleNamespace(messages=self)

    def create(self, **params: Any) -> Any:
        self.calls.append(params)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def reply() -> Any:
    return SimpleNamespace(
        content=[
            Block(type="thinking", thinking="", signature="sig"),
            Block(type="text", text="Reading."),
            Block(type="tool_use", id="tu_1", name="read_file", input={"path": "a"}),
        ],
        usage=SimpleNamespace(
            input_tokens=100, output_tokens=20, cache_read_input_tokens=50, cache_creation_input_tokens=None
        ),
        stop_reason="tool_use",
    )


def adapter(client: FakeClient, **kw: Any) -> AnthropicModelAdapter:
    args: dict[str, Any] = {
        "model": "claude-opus-5-5",
        "effort": "medium",
        "fallbacks": "default",
        "network_allowlist": ("api.anthropic.com",),
        "client": client,
        "sleep": lambda s: None,
    }
    args.update(kw)
    return AnthropicModelAdapter(**args)


REQUEST = ModelRequest(
    "coder",
    "system text",
    [
        {"role": "user", "content": [{"type": "text", "text": "brief"}]},
        {"role": "assistant", "content": [{"type": "tool_use", "id": "tu_0", "name": "read_file", "input": {}}]},
        {
            "role": "user",
            "content": [{"type": "tool_result", "tool_use_id": "tu_0", "content": "x", "is_error": False}],
        },
    ],
    [ToolSpec("read_file", "read", {"type": "object"})],
)


def test_request_and_response_translation() -> None:
    client = FakeClient([reply()])
    out = adapter(client).complete(REQUEST)
    sent = client.calls[0]
    assert sent["model"] == "claude-opus-5-5" and sent["output_config"] == {"effort": "medium"}
    assert sent["tools"][0] == {"name": "read_file", "description": "read", "input_schema": {"type": "object"}}
    assert sent["betas"] == ["server-side-fallback-2026-07-01"] and sent["fallbacks"] == "default"
    assert out.text == "Reading." and out.tool_calls[0].name == "read_file" and out.stop == "tool_use"
    assert out.input_tokens == 150 and out.output_tokens == 20
    assert out.assistant_content[0]["type"] == "thinking"  # passed back unchanged next turn


def test_transient_errors_are_retried_then_succeed() -> None:
    client = FakeClient([status_error(429), status_error(529), anthropic.APIConnectionError(request=REQ), reply()])
    assert adapter(client).complete(REQUEST).text == "Reading."
    assert len(client.calls) == 4


def test_non_transient_errors_fail_at_once() -> None:
    client = FakeClient([status_error(400), reply()])
    with pytest.raises(ModelError) as info:
        adapter(client).complete(REQUEST)
    assert not info.value.transient and len(client.calls) == 1


def test_retries_are_bounded() -> None:
    client = FakeClient([status_error(500)] * 5)
    with pytest.raises(ModelError, match="gave up after 3 attempts"):
        adapter(client, max_retries=2).complete(REQUEST)


def test_network_allowlist_and_secrets_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ModelError, match="not in network.allowlist"):
        adapter(FakeClient([]), base_url="https://evil.example.com")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(ModelError, match="ANTHROPIC_API_KEY"):
        AnthropicModelAdapter("claude-opus-5-5", network_allowlist=("api.anthropic.com",))
    with pytest.raises(ModelError, match="fallbacks"):
        adapter(FakeClient([]), fallbacks="claude-x")
    client = FakeClient([reply()])
    adapter(client, fallbacks="").complete(REQUEST)
    assert "betas" not in client.calls[0]
