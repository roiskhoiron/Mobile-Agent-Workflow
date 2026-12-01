from support.fakes import FakeTools, ScriptedModel, Turn, handoff, loop_deps

from agent.execution.application.agent_loop import ContinueRun, ExecuteRole, RoleAssignment
from agent.execution.application.ports import Limits
from agent.execution.domain.events import ContextTrimmed, RunFailed


def assign(role: str = "coder", run_id: str = "run-1") -> RoleAssignment:
    return RoleAssignment(
        run_id,
        "GH-1",
        role,
        "develop-tiket",
        1,
        "system",
        "brief",
        ("read_file", "write_file", "run_command", "submit_handoff"),
        dry_run=True,
    )


def test_completes_after_tools_and_handoff() -> None:
    model = ScriptedModel(
        {
            "coder": [
                Turn(calls=[("read_file", {"path": "src/a.py"})]),
                Turn(calls=[handoff("release")]),
                Turn(text="all done"),
            ]
        }
    )
    deps = loop_deps(model)
    out = ExecuteRole(deps)(assign())
    assert (out.status, out.stop_reason, out.summary) == ("completed", "completed", "all done")
    assert out.handoff is not None and out.handoff["next_role"] == "release"
    assert out.steps == 5 and out.tokens_used == 360
    # tool results reach the model wrapped as untrusted data
    last = model.requests[-1].messages
    assert '<untrusted_data source="tool:read_file">' in last[2]["content"][0]["content"]


def test_denied_call_is_reported_then_stops_on_repeated_denials() -> None:
    model = ScriptedModel(
        {
            "coder": [
                Turn(calls=[("write_file", {"path": "../etc/passwd"})]),
                Turn(calls=[("run_command", {"command": "rm -rf /"})]),
                Turn(text="never reached"),
            ]
        }
    )
    tools = FakeTools()
    out = ExecuteRole(loop_deps(model, tools))(assign())
    assert out.stop_reason == "policy_denied"
    assert tools.executed == []


def test_write_needs_gate_then_approve_executes_the_same_call() -> None:
    model = ScriptedModel(
        {
            "coder": [
                Turn(calls=[("write_file", {"path": "src/a.py", "content": "x"})]),
                Turn(calls=[handoff("release")]),
                Turn(text="ok"),
            ]
        }
    )
    tools = FakeTools()
    deps = loop_deps(model, tools)
    out = ExecuteRole(deps)(assign())
    assert (out.status, out.stop_reason) == ("paused", "gate_pending") and out.gate_id == "run-1.gate1"
    assert tools.executed == []
    cont = ContinueRun(deps)
    assert cont("run-1").status == "paused"  # still pending: nothing happens
    from agent.governance.application.services import ApproveGate

    ApproveGate(deps.gates.service.gates)("run-1.gate1", "rois")  # type: ignore[attr-defined]
    out = cont("run-1")
    assert out.status == "completed"
    assert [c.name for c in tools.executed] == ["write_file", "submit_handoff"]


def test_rejected_gate_returns_error_to_model() -> None:
    model = ScriptedModel({"coder": [Turn(calls=[("write_file", {"path": "src/a.py"})]), Turn(text="understood")]})
    tools = FakeTools()
    deps = loop_deps(model, tools)
    ExecuteRole(deps)(assign())
    from agent.governance.application.services import RejectGate

    RejectGate(deps.gates.service.gates)("run-1.gate1", "rois", "not now")  # type: ignore[attr-defined]
    out = ContinueRun(deps)("run-1")
    assert out.status == "completed" and tools.executed == []
    result = model.requests[-1].messages[-1]["content"][0]
    assert result["is_error"] and "REJECTED" in result["content"] and "not now" in result["content"]


def test_max_steps_and_budget_and_model_error() -> None:
    loop_forever = [Turn(calls=[("read_file", {"path": "a"})]) for _ in range(20)]
    out = ExecuteRole(loop_deps(ScriptedModel({"coder": loop_forever}), limits=Limits(max_steps=3)))(assign())
    assert out.stop_reason == "max_steps"
    out = ExecuteRole(loop_deps(ScriptedModel({"coder": loop_forever}), limits=Limits(token_budget=150)))(assign())
    assert out.stop_reason == "token_budget"
    out = ExecuteRole(loop_deps(ScriptedModel({"coder": [Turn(error="503 overloaded")]})))(assign())
    assert out.stop_reason == "fatal_error" and "503" in out.summary


def test_tool_crash_is_reported_not_fatal() -> None:
    tools = FakeTools()
    tools.fail_on.add("read_file")
    model = ScriptedModel({"coder": [Turn(calls=[("read_file", {"path": "a"})]), Turn(text="ok")]})
    assert ExecuteRole(loop_deps(model, tools))(assign()).status == "completed"
    assert "RuntimeError" in model.requests[-1].messages[-1]["content"][0]["content"]


def test_context_trimming_is_recorded() -> None:
    big = [Turn(calls=[("read_file", {"path": f"f{i}", "pad": "x" * 2000})]) for i in range(6)] + [Turn(text="ok")]
    model = ScriptedModel({"coder": big})
    deps = loop_deps(model, limits=Limits(context_limit_tokens=1500, keep_recent_results=1))
    assert ExecuteRole(deps)(assign()).status == "completed"
    events = deps.runs.events["run-1"]  # type: ignore[attr-defined]
    assert any(isinstance(e, ContextTrimmed) for e in events)
    assert "dropped to fit" in str(model.requests[-1].messages)


def test_resume_after_crash_reexecutes_unanswered_calls() -> None:
    model = ScriptedModel(
        {"coder": [Turn(calls=[("read_file", {"path": "a"}), ("read_file", {"path": "b"})]), Turn(text="ok")]}
    )
    tools = FakeTools()
    deps = loop_deps(model, tools)
    out = ExecuteRole(deps)(assign())
    assert out.status == "completed"
    # simulate a crash after the first tool result: cut the log back to that point and resume
    events = deps.runs.events["run-1"]  # type: ignore[attr-defined]
    del events[3:]
    tools.executed.clear()
    out = ContinueRun(deps)("run-1")
    assert out.status == "completed" and [c.arguments["path"] for c in tools.executed] == ["b"]
    assert not any(isinstance(e, RunFailed) for e in events)


def test_budget_crossed_stops_before_running_the_requested_tools() -> None:
    model = ScriptedModel({"coder": [Turn(calls=[("read_file", {"path": "a"})], tokens=(9000, 2000))]})
    tools = FakeTools()
    out = ExecuteRole(loop_deps(model, tools, limits=Limits(token_budget=5000)))(assign())
    assert out.stop_reason == "token_budget"
    assert tools.executed == []
