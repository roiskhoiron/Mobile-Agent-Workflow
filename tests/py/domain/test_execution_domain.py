import pytest

from agent.execution.domain.events import RunCompleted, RunPaused, RunStarted, StepCompleted
from agent.execution.domain.run import Run, RunInstructions, RunStatus
from agent.execution.domain.values import RunId, StopReason, TokenBudget, ToolCall, ToolResult
from agent.shared.kernel import DomainError


def new_run(max_steps: int = 5, limit: int = 1000) -> Run:
    return Run.start(RunId("run-1"), "GH-1", "coder", "develop-tiket", 1, max_steps, TokenBudget(limit), INSTR)


INSTR = RunInstructions("system", "brief", ("read_file",), dry_run=True)


def call(cid: str = "c1", name: str = "read_file") -> ToolCall:
    return ToolCall(cid, name, {"path": "a.txt"})


def test_run_id_and_budget_are_validated() -> None:
    with pytest.raises(DomainError):
        RunId("x")
    with pytest.raises(DomainError):
        TokenBudget(0)
    with pytest.raises(DomainError):
        TokenBudget(10).consume(-1)
    assert TokenBudget(10).consume(11).exceeded
    assert TokenBudget(10).consume(4).remaining == 6


def test_value_objects_are_immutable() -> None:
    args = {"path": "a"}
    c = ToolCall("c1", "read_file", args)
    args["path"] = "changed"
    assert c.arguments["path"] == "a"
    with pytest.raises(TypeError):
        c.arguments["path"] = "b"  # type: ignore[index]
    with pytest.raises(AttributeError):
        c.name = "x"  # type: ignore[misc]


def test_start_records_event_and_steps_consume_budget() -> None:
    run = new_run()
    run.record_model_step("hi", (call(),), "[]", 100, 20, 5)
    events = run.pull_events()
    assert isinstance(events[0], RunStarted) and isinstance(events[1], StepCompleted)
    assert run.budget.used == 120
    assert run.pull_events() == []


def test_cannot_add_step_after_run_stopped() -> None:
    run = new_run()
    run.record_model_step("done", (), "[]", 1, 1, 1)
    run.complete("ok")
    with pytest.raises(DomainError, match="completed"):
        run.record_model_step("again", (), "[]", 1, 1, 1)
    failed = new_run()
    failed.fail(StopReason.FATAL_ERROR, "boom")
    with pytest.raises(DomainError):
        failed.record_model_step("x", (), "[]", 1, 1, 1)


def test_max_steps_is_enforced() -> None:
    run = new_run(max_steps=1)
    run.record_model_step("x", (), "[]", 1, 1, 1)
    assert not run.has_step_room
    with pytest.raises(DomainError, match="max_steps"):
        run.record_model_step("y", (), "[]", 1, 1, 1)


def test_tool_result_must_answer_open_call() -> None:
    run = new_run()
    run.record_model_step("", (call("c1"),), "[]", 1, 1, 1)
    with pytest.raises(DomainError, match="open tool call"):
        run.record_tool_step(ToolResult("other", "x"), 1)
    run.record_tool_step(ToolResult("c1", "x"), 1)
    with pytest.raises(DomainError):
        run.record_tool_step(ToolResult("c1", "again"), 1)


def test_cannot_complete_with_unanswered_calls() -> None:
    run = new_run()
    run.record_model_step("", (call("c1"),), "[]", 1, 1, 1)
    with pytest.raises(DomainError, match="unanswered"):
        run.complete("x")


def test_gate_pause_and_resume() -> None:
    run = new_run()
    c = call("c1", "write_file")
    run.record_model_step("", (c,), "[]", 1, 1, 1)
    run.pause_for_gate("gate-1", c)
    assert run.status is RunStatus.PAUSED and run.stop_reason is StopReason.GATE_PENDING
    with pytest.raises(DomainError):
        run.record_tool_step(ToolResult("c1", "x"), 1)
    with pytest.raises(DomainError, match="waiting for gate"):
        run.resume("gate-2", True)
    assert run.resume("gate-1", True) == c
    assert run.status is RunStatus.RUNNING
    with pytest.raises(DomainError):
        run.resume("gate-1", True)


def test_pause_requires_open_call() -> None:
    run = new_run()
    with pytest.raises(DomainError):
        run.pause_for_gate("gate-1", call())


def test_failure_reasons_are_checked() -> None:
    run = new_run()
    with pytest.raises(DomainError):
        run.fail(StopReason.COMPLETED, "x")
    with pytest.raises(DomainError):
        run.fail(StopReason.GATE_PENDING, "x")
    run.fail(StopReason.TOKEN_BUDGET, "over")
    with pytest.raises(DomainError):
        run.fail(StopReason.MAX_STEPS, "again")


def test_replay_rebuilds_state() -> None:
    run = new_run()
    c = call("c1", "write_file")
    run.record_model_step("", (c,), "[]", 10, 5, 1)
    run.pause_for_gate("gate-1", c)
    history = run.pull_events()
    again = Run.replay(history)
    assert again.status is RunStatus.PAUSED
    assert again.pending_gate is not None and again.pending_gate.tool_call == c
    assert again.budget.used == 15 and len(again.steps) == 1
    with pytest.raises(DomainError):
        Run.replay([RunPaused("run-1", "g", c.to_dict())])
    with pytest.raises(DomainError):
        Run.replay([*history, RunCompleted("run-1", "x"), object()])  # type: ignore[list-item]


def test_unanswered_calls_after_crash() -> None:
    run = new_run()
    run.record_model_step("", (call("c1"), call("c2")), "[]", 1, 1, 1)
    run.record_tool_step(ToolResult("c1", "ok"), 1)
    assert [c.call_id for c in run.unanswered_tool_calls()] == ["c2"]


def test_instructions_are_required_and_survive_replay() -> None:
    with pytest.raises(DomainError):
        RunInstructions(" ", "b", ())
    run = new_run()
    assert Run.replay(run.pull_events()).instructions == INSTR


def test_io_guard_is_active() -> None:
    with pytest.raises(AssertionError, match="must not do I/O"):
        open("/etc/hostname")  # noqa: SIM115
