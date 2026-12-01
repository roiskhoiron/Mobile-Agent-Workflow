"""`agent` command line. Dry-run is the default for everything that writes; pass --apply to write.

agent validate-config
agent run --flow develop-tiket --ticket GH-1 [--apply] [--provider scripted --script FILE]
agent run --flow develop-tiket --epic batch-chat --tickets GH-1,GH-2
agent status [RUN_ID]          agent logs RUN_ID [--json]
agent approve GATE_ID --by NAME [--note TEXT]
agent reject  GATE_ID --by NAME [--note TEXT]
agent resume RUN_ID [--apply]
agent eval [--role ROLE]
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any

from agent.execution.application.ports import ModelError
from agent.integration.infrastructure.security import Redactor
from agent.interfaces.cli.config import RuntimeConfig, load_config
from agent.interfaces.cli.observability import Pricing, run_summary, step_records
from agent.interfaces.cli.wiring import App, build_app
from agent.shared.kernel import DomainError


def _config_path(arg: str | None) -> Path:
    if arg:
        return Path(arg)
    for base in (Path.cwd(), *Path.cwd().parents):
        candidate = base / "config" / "runtime.yaml"
        if candidate.is_file():
            return candidate
    return Path("config/runtime.yaml")


def _pricing(config: RuntimeConfig, provider: str | None) -> Pricing:
    section = config.section("provider")
    name = provider or section.get("name")
    key = "scripted" if name == "scripted" else str(section.get("model"))
    p = config.section("pricing").get(key) or {}
    return Pricing(float(p.get("input", 0.0)), float(p.get("output", 0.0)))


def _print(data: Any, as_json: bool) -> None:
    if as_json:
        print(json.dumps(data, ensure_ascii=False, indent=2, default=str))
        return
    items = data if isinstance(data, list) else [data]
    for item in items:
        if isinstance(item, dict):
            print("  ".join(f"{k}={v}" for k, v in item.items() if v not in (None, "", [], ())))
        else:
            print(item)


def _app(args: argparse.Namespace, needs_model: bool) -> App:
    config = load_config(_config_path(args.config))
    return build_app(
        config,
        dry_run=not getattr(args, "apply", False),
        provider_override=getattr(args, "provider", None),
        script=Path(args.script) if getattr(args, "script", None) else None,
        tickets_dir=Path(args.tickets_dir) if getattr(args, "tickets_dir", None) else None,
        lazy_model=not needs_model,
    )


def _summaries(app: App, args: argparse.Namespace, run_ids: list[str]) -> list[dict[str, Any]]:
    pricing = _pricing(app.config, getattr(args, "provider", None))
    redact = Redactor()
    return [run_summary(step_records(app.runs.log(r).path, pricing, redact)) for r in run_ids]


def cmd_validate(args: argparse.Namespace) -> int:
    app = _app(args, needs_model=False)
    problems = app.validate()
    roles, skills, flows = app.specs.roles(), app.specs.skills(), app.specs.flows()
    print(
        f"specs: {len(roles)} roles, {len(skills)} skills; config: {len(flows)} flows, {len(app.policy_roles)} policies"
    )
    for p in problems:
        print(f"PROBLEM: {p}")
    print("validate-config: OK" if not problems else f"validate-config: {len(problems)} problem(s)")
    return 0 if not problems else 1


def cmd_run(args: argparse.Namespace) -> int:
    app = _app(args, needs_model=True)
    if args.ticket:
        reports = [app.run_ticket(args.flow, args.ticket)]
    else:
        reports = app.run_epic(args.epic, args.flow, [t.strip() for t in args.tickets.split(",") if t.strip()])
    return _report(app, args, reports)


def cmd_resume(args: argparse.Namespace) -> int:
    app = _app(args, needs_model=True)
    return _report(app, args, [app.resume(args.run_id)])


def _report(app: App, args: argparse.Namespace, reports: list[Any]) -> int:
    mode = "APPLY" if getattr(args, "apply", False) else "DRY-RUN"
    print(f"mode: {mode}")
    for report in reports:
        _print(asdict(report), args.json)
        if report.last_run and app.runs.exists(report.last_run):
            _print(_summaries(app, args, [report.last_run])[0], args.json)
        if report.gate_id:
            gate = app.gates.view(report.gate_id)
            print(f"GATE {gate.gate_id}: {gate.reason}\n  action: {gate.action}")
            print(f"  decide: agent approve {gate.gate_id} --by <name>   |   agent reject {gate.gate_id} --by <name>")
            print(f"  then:   agent resume {report.last_run}")
    return 0


def cmd_decide(args: argparse.Namespace) -> int:
    app = _app(args, needs_model=False)
    use_case = app.approve if args.command == "approve" else app.reject
    view = use_case(args.gate_id, args.by, args.note or "")
    _print(asdict(view), args.json)
    print(f"next: agent resume {view.run_id}")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    app = _app(args, needs_model=False)
    if args.run_id:
        _print(_summaries(app, args, [args.run_id])[0], args.json)
        return 0
    pending = [asdict(g) for g in app.gates.pending()]
    print(f"pending gates: {len(pending)}")
    _print(pending, args.json)
    runs = app.runs.run_ids()
    print(f"runs: {len(runs)}")
    _print(_summaries(app, args, runs), args.json)
    return 0


def cmd_logs(args: argparse.Namespace) -> int:
    app = _app(args, needs_model=False)
    if not app.runs.exists(args.run_id):
        raise DomainError(f"no run '{args.run_id}'")
    pricing = _pricing(app.config, getattr(args, "provider", None))
    records = step_records(app.runs.log(args.run_id).path, pricing, Redactor())
    for record in records:
        print(json.dumps(record, ensure_ascii=False))
    print(json.dumps({"summary": run_summary(records)}, ensure_ascii=False))
    return 0


def cmd_eval(args: argparse.Namespace) -> int:
    from agent.interfaces.cli.evals import run_evals

    config = load_config(_config_path(args.config))
    results = run_evals(config, Path(args.dir) if args.dir else config.repo_root / "evals", args.role)
    failed = [r for r in results if not r.passed]
    for r in results:
        print(f"{'PASS' if r.passed else 'FAIL'}  {r.role:<10} {r.name}")
        for problem in r.problems:
            print(f"      - {problem}")
    print(f"evals: {len(results) - len(failed)}/{len(results)} passed")
    return 0 if results and not failed else 1


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="agent", description="Owned agent runtime for the mobiledev workflow specs.")
    p.add_argument("--config", help="path to config/runtime.yaml (default: search upward from the cwd)")
    p.add_argument("--json", action="store_true", help="print JSON")
    sub = p.add_subparsers(dest="command", required=True)

    sub.add_parser("validate-config", help="check specs + config").set_defaults(fn=cmd_validate)

    def model_opts(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--apply", action="store_true", help="really write (default: dry-run)")
        sp.add_argument("--provider", choices=["anthropic", "scripted"], help="override provider.name")
        sp.add_argument("--script", help="model script for --provider scripted")
        sp.add_argument("--tickets-dir", help="local ticket directory (default: tickets.path in config)")

    run = sub.add_parser("run", help="run a flow on a ticket or an epic")
    run.add_argument("--flow", required=True)
    target = run.add_mutually_exclusive_group(required=True)
    target.add_argument("--ticket")
    target.add_argument("--epic")
    run.add_argument("--tickets", default="", help="comma-separated ticket ids for --epic")
    model_opts(run)
    run.set_defaults(fn=cmd_run)

    resume = sub.add_parser("resume", help="continue a run after its gate was decided")
    resume.add_argument("run_id")
    model_opts(resume)
    resume.set_defaults(fn=cmd_resume)

    for name in ("approve", "reject"):
        d = sub.add_parser(name, help=f"{name} a pending gate")
        d.add_argument("gate_id")
        d.add_argument("--by", required=True, help="name of the human deciding")
        d.add_argument("--note", default="")
        d.set_defaults(fn=cmd_decide)

    status = sub.add_parser("status", help="pending gates and run summaries")
    status.add_argument("run_id", nargs="?")
    status.add_argument("--provider", choices=["anthropic", "scripted"])
    status.set_defaults(fn=cmd_status)

    logs = sub.add_parser("logs", help="JSON lines per step, derived from the event log")
    logs.add_argument("run_id")
    logs.add_argument("--provider", choices=["anthropic", "scripted"])
    logs.set_defaults(fn=cmd_logs)

    ev = sub.add_parser("eval", help="run the evals on the scripted model")
    ev.add_argument("--role")
    ev.add_argument("--dir")
    ev.set_defaults(fn=cmd_eval)
    return p


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    if args.command == "run" and args.epic and not args.tickets:
        print("agent: --epic needs --tickets", file=sys.stderr)
        return 2
    try:
        return int(args.fn(args))
    except (DomainError, ModelError) as exc:
        print(f"agent: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
