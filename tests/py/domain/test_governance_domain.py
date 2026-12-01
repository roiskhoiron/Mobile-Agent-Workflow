import pytest

from agent.governance.domain.events import GateApproved, GateRejected, GateRequested
from agent.governance.domain.gate import Approval, Gate, GateStatus
from agent.governance.domain.policy import (
    ActionRequest,
    Effect,
    PathScope,
    PermissionPolicy,
    Verdict,
    normalize_relative,
)
from agent.shared.kernel import DomainError

CODER = PermissionPolicy(
    role="coder",
    allowed_tools=frozenset({"read_file", "write_file", "run_command"}),
    scope=PathScope(read=(".",), write=("src", "docs/tickets")),
    command_allowlist=("git status", "git diff"),
    write_requires_approval=True,
)


def req(tool: str, effect: Effect, *paths: str, command: str | None = None, role: str = "coder") -> ActionRequest:
    return ActionRequest(role, tool, effect, paths, command)


def test_deny_by_default() -> None:
    policy = PermissionPolicy.deny_all("qa")
    assert policy.evaluate(req("read_file", Effect.READ, "a", role="qa")).verdict is Verdict.DENY


def test_tool_must_be_allowed_for_role() -> None:
    assert CODER.evaluate(req("ticket_update", Effect.TICKET_WRITE)).verdict is Verdict.DENY
    assert CODER.evaluate(req("read_file", Effect.READ, "a", role="qa")).verdict is Verdict.DENY


def test_path_scope_blocks_traversal_and_outside_writes() -> None:
    assert CODER.evaluate(req("read_file", Effect.READ, "README.md")).allowed
    for bad in ("../etc/passwd", "/etc/passwd", "src/../../x", "~/x", "C:/x"):
        assert CODER.evaluate(req("read_file", Effect.READ, bad)).verdict is Verdict.DENY
    assert CODER.evaluate(req("write_file", Effect.WRITE, "README.md")).verdict is Verdict.DENY
    assert CODER.evaluate(req("write_file", Effect.WRITE, "srcx/a.py")).verdict is Verdict.DENY
    assert normalize_relative("src/./a/../b") == "src/b"


def test_write_inside_scope_needs_approval() -> None:
    decision = CODER.evaluate(req("write_file", Effect.WRITE, "src/a.py"))
    assert decision.verdict is Verdict.NEEDS_APPROVAL
    free = PermissionPolicy(
        "coder", frozenset({"write_file"}), PathScope(write=("src",)), write_requires_approval=False
    )
    assert free.evaluate(req("write_file", Effect.WRITE, "src/a.py")).allowed


def test_gated_tools_always_need_approval() -> None:
    p = PermissionPolicy(
        "release", frozenset({"ticket_update"}), gated_tools=frozenset({"ticket_update"}), write_requires_approval=False
    )
    assert p.evaluate(req("ticket_update", Effect.TICKET_WRITE, role="release")).verdict is Verdict.NEEDS_APPROVAL


def test_command_allowlist() -> None:
    assert CODER.evaluate(req("run_command", Effect.COMMAND, command="git status")).allowed
    assert CODER.evaluate(req("run_command", Effect.COMMAND, command="git diff --stat")).allowed
    for bad in ("git push", "rm -rf /", "git status; rm -rf /", "git status && x", "echo $(id)", ""):
        assert CODER.evaluate(req("run_command", Effect.COMMAND, command=bad)).verdict is Verdict.DENY


def test_scope_must_stay_in_workspace() -> None:
    with pytest.raises(DomainError):
        PathScope(write=("../x",))


def test_gate_lifecycle() -> None:
    gate = Gate.request("gate-1", "run-1", "GH-1", "coder", "write needs approval", "write_file src/a.py")
    assert isinstance(gate.pull_events()[0], GateRequested)
    gate.approve(Approval("rois", True))
    assert gate.status is GateStatus.APPROVED
    assert isinstance(gate.pull_events()[0], GateApproved)
    with pytest.raises(DomainError, match="already approved"):
        gate.reject(Approval("rois", False))


def test_gate_rules() -> None:
    gate = Gate.request("gate-2", "run-1", "GH-1", "coder", "r", "a")
    with pytest.raises(DomainError):
        Approval(" ", True)
    with pytest.raises(DomainError, match="cannot approve"):
        gate.approve(Approval("coder", True))
    with pytest.raises(DomainError):
        gate.approve(Approval("rois", False))
    gate.reject(Approval("rois", False, "no"))
    assert gate.status is GateStatus.REJECTED
    with pytest.raises(DomainError):
        Gate.request("x", "r", "t", "coder", "r", "a")
    with pytest.raises(DomainError):
        Gate.request("gate-3", "r", "t", "coder", "", "a")


def test_gate_replay() -> None:
    gate = Gate.request("gate-1", "run-1", "GH-1", "coder", "r", "a")
    gate.reject(Approval("rois", False, "no"))
    again = Gate.replay(gate.pull_events())
    assert again.status is GateStatus.REJECTED and again.approval == Approval("rois", False, "no")
    with pytest.raises(DomainError):
        Gate.replay([GateRejected("gate-1", "run-1", "rois")])


def test_gated_commands_need_approval_and_metacharacters_never_pass() -> None:
    p = PermissionPolicy(
        "release", frozenset({"run_command"}), command_allowlist=("git status",), gated_commands=("git push origin",)
    )
    assert (
        p.evaluate(req("run_command", Effect.COMMAND, command="git push origin fix/GH-1", role="release")).verdict
        is Verdict.NEEDS_APPROVAL
    )
    assert (
        p.evaluate(req("run_command", Effect.COMMAND, command="git push upstream main", role="release")).verdict
        is Verdict.DENY
    )
    assert (
        p.evaluate(req("run_command", Effect.COMMAND, command="git push origin x; rm -rf /", role="release")).verdict
        is Verdict.DENY
    )


def test_git_and_runtime_state_are_never_writable() -> None:
    scope = PathScope(write=(".",))
    assert scope.allows_write("src/a.py")
    for path in (".git/config", ".agent/runs/x/events.jsonl", "./.git/HEAD"):
        assert not scope.allows_write(path)


def test_allowlisted_commands_cannot_write_or_reach_outside_through_arguments() -> None:
    for bad in (
        "git log --output=/tmp/x",
        "git diff --output x",
        "git diff --ext-diff",
        "git status /etc",
        "git diff ../other-repo",
        "git log ~/.ssh",
        "git diff --no-index /etc/passwd x",
    ):
        assert CODER.evaluate(req("run_command", Effect.COMMAND, command=bad)).verdict is Verdict.DENY, bad
    assert CODER.evaluate(req("run_command", Effect.COMMAND, command="git diff src/app.py")).allowed


def test_ordinary_arguments_still_pass() -> None:
    policy = PermissionPolicy(
        "release",
        frozenset({"run_command"}),
        command_allowlist=("git log", "git diff", "git show"),
        gated_commands=("git push origin", "xcodebuild test"),
    )
    for ok in ("git log main..develop --oneline", "git diff HEAD~1 -- src/a.py", "git show HEAD:src/a.py"):
        assert policy.evaluate(req("run_command", Effect.COMMAND, command=ok, role="release")).allowed, ok
    for gated in ("git push origin fix/GH-1", "xcodebuild test -scheme App -destination platform=iOS"):
        verdict = policy.evaluate(req("run_command", Effect.COMMAND, command=gated, role="release")).verdict
        assert verdict is Verdict.NEEDS_APPROVAL, gated
