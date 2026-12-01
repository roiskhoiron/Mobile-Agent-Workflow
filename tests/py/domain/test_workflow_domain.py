import pytest

from agent.shared.kernel import DomainError
from agent.workflow.domain.events import HandoffProduced
from agent.workflow.domain.model import (
    Epic,
    FlowStep,
    Handoff,
    HandoffStatus,
    Role,
    Skill,
    SkillFlow,
    TicketId,
    TicketStatus,
)

FLOW = SkillFlow(
    "develop-tiket",
    "develop-tiket",
    (
        FlowStep("spv", "plan", "rencana"),
        FlowStep("coder", "code", "perubahan"),
        FlowStep("release", "pr", "ringkasan", next_status=TicketStatus.READY_TO_REVIEW),
    ),
    start_status=TicketStatus.IN_PROGRESS,
)


def epic() -> Epic:
    e = Epic("batch-chat", FLOW.name)
    e.add_ticket(TicketId("GH-1"), "Fix login", TicketStatus.IN_PROGRESS)
    return e


def ready(role: str, next_role: str | None) -> Handoff:
    return Handoff(
        TicketId("GH-1"), role, "x", HandoffStatus.READY, "done", outputs={"file": "a.md"}, next_role=next_role
    )


def test_ids_and_names() -> None:
    for bad in ("gh1", "GH-", "1-2", "GH 1"):
        with pytest.raises(DomainError):
            TicketId(bad)
    with pytest.raises(DomainError):
        Role("Coder", "d", "i")
    with pytest.raises(DomainError):
        Role("coder", "d", " ")
    with pytest.raises(DomainError):
        Skill("develop-tiket", "d", "")
    with pytest.raises(DomainError):
        Epic("Bad Epic", "f")


def test_flow_rules() -> None:
    with pytest.raises(DomainError):
        SkillFlow("x", "x", ())
    with pytest.raises(DomainError, match="Done"):
        SkillFlow("x", "x", (FlowStep("a", "p", "o", next_status=TicketStatus.DONE),))
    assert FLOW.next_role(0) == "coder" and FLOW.next_role(2) is None
    with pytest.raises(DomainError):
        FLOW.step(3)


def test_handoff_schema() -> None:
    with pytest.raises(DomainError):
        Handoff(TicketId("GH-1"), "spv", "x", HandoffStatus.READY, "s")
    with pytest.raises(DomainError):
        Handoff(TicketId("GH-1"), "spv", "x", HandoffStatus.NEEDS_ANSWER, "s")
    with pytest.raises(DomainError):
        Handoff(TicketId("GH-1"), "spv", "x", HandoffStatus.CANNOT, "")
    h = ready("spv", "coder")
    with pytest.raises(TypeError):
        h.outputs["x"] = "y"  # type: ignore[index]


def test_handoffs_advance_the_flow_in_order() -> None:
    e = epic()
    with pytest.raises(DomainError, match="belongs to 'spv'"):
        e.record_handoff(FLOW, ready("coder", "release"))
    with pytest.raises(DomainError, match="flow expects 'coder'"):
        e.record_handoff(FLOW, ready("spv", "release"))
    e.record_handoff(FLOW, ready("spv", "coder"))
    e.record_handoff(FLOW, ready("coder", "release"))
    e.record_handoff(FLOW, ready("release", None))
    t = e.ticket("GH-1")
    assert t.position == 3 and t.status is TicketStatus.READY_TO_REVIEW
    assert e.is_flow_finished(FLOW, "GH-1")
    assert all(isinstance(ev, HandoffProduced) for ev in e.pull_events())


def test_not_ready_handoff_does_not_advance() -> None:
    e = epic()
    e.record_handoff(
        FLOW, Handoff(TicketId("GH-1"), "spv", "x", HandoffStatus.NEEDS_ANSWER, "q", questions=("which api?",))
    )
    assert e.ticket("GH-1").position == 0


def test_ticket_cannot_be_done_while_gate_pending() -> None:
    e = epic()
    for role, nxt in (("spv", "coder"), ("coder", "release"), ("release", None)):
        e.record_handoff(FLOW, ready(role, nxt))
    e.await_gate("GH-1", "gate-1")
    with pytest.raises(DomainError, match="pending"):
        e.mark_done("GH-1", by_human=True)
    e.clear_gate("GH-1", "gate-1")
    with pytest.raises(DomainError, match="only a human"):
        e.mark_done("GH-1", by_human=False)
    e.mark_done("GH-1", by_human=True)
    assert e.ticket("GH-1").status is TicketStatus.DONE


def test_gate_blocks_progress() -> None:
    e = epic()
    e.await_gate("GH-1", "gate-1")
    with pytest.raises(DomainError):
        e.start_step("GH-1", "run-1")
    with pytest.raises(DomainError):
        e.record_handoff(FLOW, ready("spv", "coder"))
    with pytest.raises(DomainError):
        e.await_gate("GH-1", "gate-2")
    with pytest.raises(DomainError):
        e.clear_gate("GH-1", "gate-2")


def test_done_requires_ready_to_review_and_unique_tickets() -> None:
    e = epic()
    with pytest.raises(DomainError):
        e.mark_done("GH-1", by_human=True)
    with pytest.raises(DomainError):
        e.add_ticket(TicketId("GH-1"), "dup")
    with pytest.raises(DomainError):
        e.ticket("GH-9")


def test_clear_gate_keeps_human_note_and_can_reset_attempts() -> None:
    e = epic()
    e.start_step("GH-1", "run-1")
    assert e.find_ticket_by_run("run-1") is e.ticket("GH-1")
    e.await_gate("GH-1", "gate-1")
    e.clear_gate("GH-1", "gate-1", human_note=" use the v2 API ", retry=True)
    t = e.ticket("GH-1")
    assert t.human_notes == ["use the v2 API"] and t.attempts == 0 and t.active_run is None
