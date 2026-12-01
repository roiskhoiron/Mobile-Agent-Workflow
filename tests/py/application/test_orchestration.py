import pytest
from support.fakes import Turn, handoff, world

from agent.governance.application.services import ApproveGate, RejectGate
from agent.shared.kernel import DomainError
from agent.workflow.application.orchestration import ResumeRun, RunEpic, RunTicket


def happy_script() -> dict[str, list[Turn]]:
    return {
        "spv": [Turn(calls=[handoff("coder")]), Turn(text="planned")],
        "coder": [
            Turn(calls=[("write_file", {"path": "src/a.py", "content": "x"})]),
            Turn(calls=[handoff("release")]),
            Turn(text="coded"),
        ],
        "release": [Turn(calls=[handoff(None)]), Turn(text="released")],
    }


def test_flow_pauses_at_gate_and_resumes_to_the_end() -> None:
    w = world(happy_script())
    report = RunTicket(w.runner)("develop-tiket", "GH-1")
    assert (report.state, report.position, report.gate_id) == ("paused", 1, "GH-1-coder-2.gate1")
    assert ResumeRun(w.runner)("GH-1-coder-2").state == "paused"  # gate still pending
    ApproveGate(w.gates.gates)("GH-1-coder-2.gate1", "rois", "fine")
    report = ResumeRun(w.runner)("GH-1-coder-2")
    assert (report.state, report.status, report.position) == ("finished", "ready_to_review", 3)
    assert set(w.docs.published) == {("GH-1", "rencana"), ("GH-1", "perubahan"), ("GH-1", "ringkasan")}
    assert w.tickets.updates == [("GH-1", "ready_to_review", True)]


def test_each_role_gets_only_its_context() -> None:
    w = world(happy_script())
    RunTicket(w.runner)("develop-tiket", "GH-1")
    spv = next(r for r in w.model.requests if r.role == "spv")
    coder = next(r for r in w.model.requests if r.role == "coder")
    assert "You are the spv." in spv.system and "Shared rules." in spv.system
    assert "You are the coder." in coder.system and "You are the spv." not in coder.system
    assert "Shared rules." not in coder.system  # only steps that list a shared doc get it
    brief = coder.messages[0]["content"][0]["text"]
    assert '<untrusted_data source="ticket:GH-1">' in brief and 'source="handoff:spv"' in brief


def test_retry_then_escalate_then_retry_after_approval() -> None:
    script = happy_script()
    script["spv"] = [Turn(text="forgot the handoff")]
    w = world(script, retry_limit=2)
    report = RunTicket(w.runner)("develop-tiket", "GH-1")
    assert report.state == "escalated" and report.position == 0
    assert sum(1 for r in w.model.requests if r.role == "spv") == 2
    gate = report.gate_id
    assert gate is not None
    w.model.script["spv"] = [Turn(calls=[handoff("coder")]), Turn(text="planned")]
    ApproveGate(w.gates.gates)(gate, "rois", "remember submit_handoff")
    report = ResumeRun(w.runner)(report.last_run or "")
    assert report.state == "paused" and report.position == 1
    assert "remember submit_handoff" in w.model.requests[-1].messages[0]["content"][0]["text"]


def test_rejected_escalation_halts() -> None:
    script = happy_script()
    script["spv"] = [Turn(text="no handoff")]
    w = world(script, retry_limit=1)
    report = RunTicket(w.runner)("develop-tiket", "GH-1")
    RejectGate(w.gates.gates)(report.gate_id or "", "rois")
    assert ResumeRun(w.runner)(report.last_run or "").state == "halted"


def test_needs_answer_handoff_escalates() -> None:
    script = happy_script()
    script["spv"] = [Turn(calls=[handoff(None, "needs_answer", questions=["Which API version?"])]), Turn(text="?")]
    w = world(script)
    report = RunTicket(w.runner)("develop-tiket", "GH-1")
    assert report.state == "escalated"
    assert "Which API version?" in w.gates.view(report.gate_id or "").reason


def test_flow_start_status_is_checked() -> None:
    w = world(happy_script())
    w.tickets.tickets["GH-1"] = w.tickets.tickets["GH-1"].__class__("GH-1", "x", "y", "todo")
    with pytest.raises(DomainError, match="starts from 'in_progress'"):
        RunTicket(w.runner)("develop-tiket", "GH-1")
    with pytest.raises(DomainError, match="unknown flow"):
        RunEpic(w.runner)("e-1", "nope", ["GH-1"])
