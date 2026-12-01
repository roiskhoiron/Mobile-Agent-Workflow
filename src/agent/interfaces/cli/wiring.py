"""Composition root: the only place that knows every adapter. Swapping the provider happens here."""

from __future__ import annotations

import importlib
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from agent.execution.application.agent_loop import ContinueRun, ExecuteRole, LoopDeps
from agent.execution.application.ports import Limits, ModelPort, ModelReply, ModelRequest
from agent.execution.infrastructure.file_runs import FileRunRepository, SystemClock
from agent.execution.infrastructure.governance_bridge import GateDeskBridge, PermissionBridge
from agent.governance.application.services import ApproveGate, GateService, PermissionService, RejectGate
from agent.governance.infrastructure.file_gates import FileGateRepository
from agent.governance.infrastructure.policy_loader import load_policies
from agent.integration.infrastructure.anthropic_model import AnthropicModelAdapter
from agent.integration.infrastructure.local_platforms import LocalDocsPlatform, LocalTicketPlatform
from agent.integration.infrastructure.scripted_model import ScriptedModelAdapter
from agent.integration.infrastructure.workspace_tools import TOOLS, WorkspaceTools
from agent.interfaces.cli.config import ConfigError, RuntimeConfig
from agent.workflow.application.orchestration import FlowRunner, ResumeRun, RunEpic, RunTicket, validate_config
from agent.workflow.application.ports import FlowSettings
from agent.workflow.infrastructure.bridges import RoleRunnerBridge, WorkflowGatesBridge
from agent.workflow.infrastructure.file_epics import FileEpicRepository
from agent.workflow.infrastructure.ids import TimestampIds
from agent.workflow.infrastructure.spec_loader import FileSpecRepository


def build_model(config: RuntimeConfig, provider_override: str | None = None, script: Path | None = None) -> ModelPort:
    provider = dict(config.section("provider"))
    name = provider_override or provider.get("name")
    if name == "scripted":
        path = script or (config.repo_root / str(provider.get("script", "")))
        return ScriptedModelAdapter.from_file(path)
    if name == "anthropic":
        return AnthropicModelAdapter(
            model=str(provider.get("model")),
            max_tokens=int(provider.get("max_tokens", 16000)),
            effort=str(provider.get("effort") or ""),
            timeout_s=float(provider.get("timeout_s", 300)),
            max_retries=int(provider.get("max_retries", 3)),
            base_url=str(provider.get("base_url", "https://api.anthropic.com")),
            api_key_env=str(provider.get("api_key_env", "ANTHROPIC_API_KEY")),
            fallbacks=str(provider.get("fallbacks") or ""),
            network_allowlist=tuple(config.section("network").get("allowlist") or ()),
        )
    if isinstance(name, str) and ":" in name:  # any adapter class: "package.module:Class", built from provider.options
        module_name, _, class_name = name.partition(":")
        try:
            factory = getattr(importlib.import_module(module_name), class_name)
        except (ImportError, AttributeError) as exc:
            raise ConfigError(f"provider '{name}' cannot be loaded: {exc}") from exc
        model = factory(**dict(provider.get("options") or {}))
        if not callable(getattr(model, "complete", None)):
            raise ConfigError(f"provider '{name}' does not implement ModelPort.complete")
        return cast(ModelPort, model)
    raise ConfigError(f"unknown provider '{name}'")


@dataclass
class App:
    config: RuntimeConfig
    specs: FileSpecRepository
    runs: FileRunRepository
    gates: GateService
    approve: ApproveGate
    reject: RejectGate
    run_ticket: RunTicket
    run_epic: RunEpic
    resume: ResumeRun
    tickets: LocalTicketPlatform
    epics: FileEpicRepository
    tools_by_role: dict[str, tuple[str, ...]]
    policy_roles: set[str]

    def validate(self) -> list[str]:
        return validate_config(self.specs, self.policy_roles, set(TOOLS), self.tools_by_role)


def build_app(
    config: RuntimeConfig,
    dry_run: bool = True,
    model: ModelPort | None = None,
    provider_override: str | None = None,
    script: Path | None = None,
    tickets_dir: Path | None = None,
    lazy_model: bool = False,
) -> App:
    workspace, state = config.workspace, config.state_dir
    roles_cfg = config.section("roles")
    policies = load_policies(roles_cfg)
    tools_by_role = {r: tuple(str(t) for t in (raw.get("tools") or ())) for r, raw in roles_cfg.items()}
    tickets = LocalTicketPlatform(
        tickets_dir or (workspace / str(config.section("tickets").get("path", ".agent/tickets")))
    )
    tools = WorkspaceTools(
        workspace,
        tickets,
        config.limit("max_tool_output_chars", 20000),
        config.limit("command_timeout_s", 120),
        tuple(config.section("tools").get("readonly_commands") or ()),
    )
    gate_repo = FileGateRepository(state)
    gate_service = GateService(gate_repo)
    runs = FileRunRepository(state)
    limits = Limits(
        max_steps=config.limit("max_steps", 30),
        token_budget=config.limit("token_budget", 200_000),
        context_limit_tokens=config.limit("context_limit_tokens", 150_000),
        keep_recent_results=config.limit("keep_recent_results", 4),
        max_policy_denials=config.limit("max_policy_denials", 3),
    )
    if model is None and not lazy_model:
        model = build_model(config, provider_override, script)
    deps = LoopDeps(
        model=model if model is not None else _NoModel(),
        tools=tools,
        permissions=PermissionBridge(PermissionService(policies)),
        gates=GateDeskBridge(gate_service),
        runs=runs,
        clock=SystemClock(),
        limits=limits,
    )
    specs = FileSpecRepository(
        config.repo_root,
        config.section("specs"),
        config.section("flows"),
        str(config.section("prompt").get("preamble") or ""),
    )
    epics = FileEpicRepository(state)
    runner = FlowRunner(
        specs,
        epics,
        tickets,
        LocalDocsPlatform(workspace, str(config.section("docs").get("path", "docs"))),
        RoleRunnerBridge(ExecuteRole(deps), ContinueRun(deps)),
        WorkflowGatesBridge(gate_service),
        TimestampIds(),
        FlowSettings(dry_run=dry_run, retry_limit=config.limit("retry_limit", 2), tools_by_role=tools_by_role),
    )
    return App(
        config,
        specs,
        runs,
        gate_service,
        ApproveGate(gate_repo),
        RejectGate(gate_repo),
        RunTicket(runner),
        RunEpic(runner),
        ResumeRun(runner),
        tickets,
        epics,
        tools_by_role,
        set(policies),
    )


class _NoModel:
    """Stands in when a command needs no model (status, logs, approve). Calling it is a bug."""

    def complete(self, request: ModelRequest) -> ModelReply:
        raise ConfigError("this command was started without a model")
