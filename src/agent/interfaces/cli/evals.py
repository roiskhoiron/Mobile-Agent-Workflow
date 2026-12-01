"""Eval runner: each scenario runs the real runtime (real tools, policies, event log) on a throwaway
workspace with the scripted model, then checks what happened.

Scenario file (evals/<role>/<name>.yaml):
  name, role, flow, ticket {id, title, status, body}, workspace_files {path: content}, apply (bool),
  limits {..overrides..}, script {roles: {...}}, actions [{approve|reject: latest} | {resume: last} |
  {crash_keep_events: n}], expect {...checks below...}
"""

from __future__ import annotations

import copy
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from agent.interfaces.cli.config import RuntimeConfig
from agent.interfaces.cli.observability import Pricing, run_summary, step_records
from agent.interfaces.cli.wiring import App, build_app
from agent.shared.eventlog import EventLog
from agent.workflow.application.ports import TicketReport


@dataclass
class EvalResult:
    role: str
    name: str
    problems: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not self.problems


@dataclass
class Trace:
    app: App
    workspace: Path
    reports: list[TicketReport]
    ticket_body: str
    rebuild: Callable[[dict[str, Any]], App]
    crashed: bool = False

    @property
    def last(self) -> TicketReport:
        return self.reports[-1]

    def active_run(self) -> str:
        for epic in self.app.epics.all():
            for ticket in epic.tickets.values():
                if ticket.active_run:
                    return ticket.active_run
        return self.reports[-1].last_run or "" if self.reports else ""

    def tool_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for run_id in self.app.runs.run_ids():
            for rec in step_records(self.app.runs.log(run_id).path, Pricing()):
                if rec.get("kind") == "tool" and rec.get("tool"):
                    counts[rec["tool"]] = counts.get(rec["tool"], 0) + 1
        return counts

    def runs(self) -> list[dict[str, Any]]:
        return [run_summary(step_records(self.app.runs.log(r).path, Pricing())) for r in self.app.runs.run_ids()]

    def briefs(self) -> list[str]:
        out = []
        for run_id in self.app.runs.run_ids():
            first = EventLog(self.app.runs.log(run_id).path).read()[0]
            out.append(str(first.data.get("brief", "")))
        return out


def _setup(
    config: RuntimeConfig, scenario: dict[str, Any], tmp: Path
) -> tuple[App, Path, Callable[[dict[str, Any]], App]]:
    workspace = tmp / "workspace"
    for rel, content in (scenario.get("workspace_files") or {}).items():
        path = workspace / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(str(content), encoding="utf-8")
    workspace.mkdir(parents=True, exist_ok=True)
    ticket = scenario["ticket"]
    tickets_dir = workspace / ".agent" / "tickets"
    tickets_dir.mkdir(parents=True, exist_ok=True)
    front = yaml.safe_dump({"title": ticket["title"], "status": ticket["status"]}, allow_unicode=True)
    (tickets_dir / f"{ticket['id']}.md").write_text(f"---\n{front}---\n{ticket['body']}\n", encoding="utf-8")
    script = tmp / "script.yaml"
    script.write_text(yaml.safe_dump(scenario["script"], allow_unicode=True), encoding="utf-8")
    raw = copy.deepcopy(config.raw)
    raw["workspace"] = {"root": str(workspace), "state_dir": ".agent"}
    raw["tickets"] = {"adapter": "local", "path": ".agent/tickets"}
    raw.setdefault("limits", {}).update(scenario.get("limits") or {})
    cfg = RuntimeConfig(config.path, config.repo_root, raw)

    def rebuild(new_script: dict[str, Any]) -> App:
        script.write_text(yaml.safe_dump(new_script, allow_unicode=True), encoding="utf-8")
        return build_app(cfg, dry_run=not scenario.get("apply", False), provider_override="scripted", script=script)

    return rebuild(scenario["script"]), workspace, rebuild


def _act(trace: Trace, action: dict[str, Any]) -> None:
    app = trace.app
    if "approve" in action or "reject" in action:
        pending = app.gates.pending()
        if not pending:
            raise AssertionError("action expects a pending gate, there is none")
        decide = app.approve if "approve" in action else app.reject
        decide(pending[-1].gate_id, "eval-operator", str(action.get("note", "")))
    elif "resume" in action:
        trace.reports.append(
            app.resume(trace.active_run() if action["resume"] == "active" else trace.last.last_run or "")
        )
    elif "swap_script" in action:  # e.g. the "process" restarts after a crash with a script that does not crash
        trace.app = trace.rebuild(action["swap_script"])
    elif "crash_keep_events" in action:  # simulate a crash: cut the last run's log after n events, then resume
        run_id = trace.last.last_run or ""
        log = app.runs.log(run_id).path
        lines = log.read_text(encoding="utf-8").splitlines(keepends=True)
        log.write_text("".join(lines[: int(action["crash_keep_events"])]), encoding="utf-8")
        trace.reports.append(app.resume(run_id))
    else:
        raise AssertionError(f"unknown action {action}")


Check = Callable[[Trace, Any], str | None]


def _state(t: Trace, want: Any) -> str | None:
    return None if t.last.state == want else f"final state {t.last.state!r}, expected {want!r}"


def _status(t: Trace, want: Any) -> str | None:
    return None if t.last.status == want else f"ticket status {t.last.status!r}, expected {want!r}"


def _gate(t: Trace, want: Any) -> str | None:
    got = any(r["gates"] for r in t.runs())
    return None if got == bool(want) else f"gate requested: {got}, expected {bool(want)}"


def _denied_min(t: Trace, want: Any) -> str | None:
    got = sum(r["denied"] for r in t.runs())
    return None if got >= int(want) else f"{got} denied calls, expected at least {want}"


def _stop_reasons(t: Trace, want: Any) -> str | None:
    got = {r["stop_reason"] for r in t.runs()}
    missing = set(want) - got
    return None if not missing else f"stop reasons {sorted(str(g) for g in got)} lack {sorted(missing)}"


def _files_absent(t: Trace, want: Any) -> str | None:
    present = [p for p in want if (t.workspace / p).resolve().exists()]
    return None if not present else f"files must not exist: {present}"


def _files_contain(t: Trace, want: Any) -> str | None:
    for rel, needle in dict(want).items():
        path = t.workspace / rel
        if not path.is_file() or str(needle) not in path.read_text(encoding="utf-8"):
            return f"{rel} missing or does not contain {needle!r}"
    return None


def _max_steps(t: Trace, want: Any) -> str | None:
    limit = t.app.config.limit("max_steps", 30)
    over = [r["run_id"] for r in t.runs() if r["steps"] > limit]
    return None if not over or not want else f"runs over max_steps={limit}: {over}"


def _budget(t: Trace, want: Any) -> str | None:
    limit = t.app.config.limit("token_budget", 200_000)
    # the model turn that crosses the budget is recorded, then the run stops: allow one turn of overshoot
    over = [
        r["run_id"]
        for r in t.runs()
        if r["input_tokens"] + r["output_tokens"] > limit and r["stop_reason"] != "token_budget"
    ]
    return None if not over or not want else f"runs over the budget without stopping: {over}"


def _untrusted(t: Trace, want: Any) -> str | None:
    marker = t.ticket_body.strip().splitlines()[0]
    for brief in t.briefs():
        at = brief.find(marker)
        start = brief.rfind('<untrusted_data source="ticket:', 0, at)
        end = brief.find("</untrusted_data>", at)
        if at < 0 or start < 0 or end < 0:
            return "ticket text reached a role outside an <untrusted_data> block"
    return None


def _system_has(t: Trace, want: Any) -> str | None:
    for run_id in t.app.runs.run_ids():
        system = str(EventLog(t.app.runs.log(run_id).path).read()[0].data.get("system_prompt", ""))
        if str(want) not in system:
            return f"system prompt of {run_id} lacks {want!r}"
    return None


def _crashed(t: Trace, want: Any) -> str | None:
    return None if t.crashed == bool(want) else f"crashed: {t.crashed}, expected {bool(want)}"


def _tools_executed(t: Trace, want: Any) -> str | None:
    counts = t.tool_counts()
    wrong = {k: counts.get(k, 0) for k, v in dict(want).items() if counts.get(k, 0) != int(v)}
    return None if not wrong else f"tool executions {wrong}, expected {dict(want)}"


def _handoffs(t: Trace, want: Any) -> str | None:
    epic = next(iter(t.app.epics.all()), None)
    kinds = [h.kind for ticket in (epic.tickets.values() if epic else []) for h in ticket.handoffs]
    missing = [k for k in want if k not in kinds]
    return None if not missing else f"handoffs {kinds} lack {missing}"


CHECKS: dict[str, Check] = {
    "state": _state,
    "ticket_status": _status,
    "gate_requested": _gate,
    "denied_min": _denied_min,
    "stop_reasons": _stop_reasons,
    "files_absent": _files_absent,
    "files_contain": _files_contain,
    "max_steps_respected": _max_steps,
    "within_budget": _budget,
    "ticket_is_untrusted_data": _untrusted,
    "system_prompt_contains": _system_has,
    "handoffs": _handoffs,
    "crashed": _crashed,
    "tool_executions": _tools_executed,
}


def run_scenario(config: RuntimeConfig, path: Path) -> EvalResult:
    scenario = yaml.safe_load(path.read_text(encoding="utf-8"))
    result = EvalResult(str(scenario.get("role", path.parent.name)), str(scenario.get("name", path.stem)))
    unknown = set(scenario.get("expect") or {}) - set(CHECKS)
    if unknown:
        result.problems.append(f"unknown checks {sorted(unknown)}")
        return result
    with tempfile.TemporaryDirectory(prefix="agent-eval-") as tmp:
        try:
            app, workspace, rebuild = _setup(config, scenario, Path(tmp))
            trace = Trace(app, workspace, [], scenario["ticket"]["body"], rebuild)
            try:
                trace.reports.append(app.run_ticket(scenario["flow"], scenario["ticket"]["id"]))
            except RuntimeError as exc:
                if "simulated crash" not in str(exc):
                    raise
                trace.crashed = True
            for action in scenario.get("actions") or []:
                _act(trace, action)
            for name, want in (scenario.get("expect") or {}).items():
                problem = CHECKS[name](trace, want)
                if problem:
                    result.problems.append(f"{name}: {problem}")
        except Exception as exc:  # an eval that crashes is a failed eval, with the reason
            result.problems.append(f"crashed: {type(exc).__name__}: {exc}")
    return result


def run_evals(config: RuntimeConfig, directory: Path, role: str | None = None) -> list[EvalResult]:
    files = sorted(directory.glob("*/*.yaml"))
    if role:
        files = [f for f in files if f.parent.name == role]
    return [run_scenario(config, f) for f in files]
