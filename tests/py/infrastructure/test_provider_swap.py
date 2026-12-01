"""Swapping the provider = a config change + one adapter. No other code changes."""

from pathlib import Path

import pytest

from agent.execution.application.ports import ModelRequest
from agent.interfaces.cli.config import ConfigError, RuntimeConfig, load_config
from agent.interfaces.cli.wiring import build_model

REPO = Path(__file__).resolve().parents[3]


def with_provider(provider: dict[str, object]) -> RuntimeConfig:
    base = load_config(REPO / "config" / "runtime.yaml")
    raw = dict(base.raw)
    raw["provider"] = provider
    return RuntimeConfig(base.path, base.repo_root, raw)


def test_any_adapter_class_from_config() -> None:
    model = build_model(with_provider({"name": "support.echo_model:EchoModel", "options": {"greeting": "halo"}}))
    reply = model.complete(ModelRequest("qa", "s", [], []))
    assert reply.text == "halo qa"


def test_bad_provider_names_fail_clearly() -> None:
    with pytest.raises(ConfigError, match="cannot be loaded"):
        build_model(with_provider({"name": "support.nope:Missing"}))
    with pytest.raises(ConfigError, match="ModelPort"):
        build_model(with_provider({"name": "pathlib:PurePath"}))
