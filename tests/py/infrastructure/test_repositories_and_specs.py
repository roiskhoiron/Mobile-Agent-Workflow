from pathlib import Path

import pytest

from agent.execution.domain.run import Run, RunInstructions, RunStatus
from agent.execution.domain.values import RunId, TokenBudget, ToolCall
from agent.execution.infrastructure.file_runs import FileRunRepository
from agent.governance.domain.gate import Approval, Gate
from agent.governance.infrastructure.file_gates import FileGateRepository
from agent.governance.infrastructure.policy_loader import load_policies
from agent.interfaces.cli.config import ConfigError, load_config
from agent.shared.kernel import DomainError
from agent.workflow.domain.model import Epic, Handoff, HandoffStatus, TicketId
from agent.workflow.infrastructure.file_epics import FileEpicRepository
from agent.workflow.infrastructure.spec_loader import FileSpecRepository

REPO = Path(__file__).resolve().parents[3]


def new_run() -> Run:
    return Run.start(
        RunId("GH-1-coder-1"),
        "GH-1",
        "coder",
        "develop-tiket",
        1,
        10,
        TokenBudget(1000),
        RunInstructions("sys", "brief", ("write_file",)),
    )


def test_run_log_is_append_only_and_replays(tmp_path: Path) -> None:
    repo = FileRunRepository(tmp_path)
    run = new_run()
    call = ToolCall("c1", "write_file", {"path": "src/a"})
    run.record_model_step("", (call,), "[]", 10, 5, 3)
    repo.save(run)
    log = repo.log("GH-1-coder-1").path
    first = log.read_text()
    run.pause_for_gate("GH-1-coder-1.gate1", call)
    repo.save(run)
    assert log.read_text().startswith(first)  # only appended
    again = repo.get("GH-1-coder-1")
    assert again.status is RunStatus.PAUSED and again.budget.used == 15
    assert repo.run_ids() == ["GH-1-coder-1"]


def test_torn_last_line_is_ignored_but_corruption_is_reported(tmp_path: Path) -> None:
    repo = FileRunRepository(tmp_path)
    run = new_run()
    repo.save(run)
    log = repo.log("GH-1-coder-1").path
    with log.open("a") as f:
        f.write('{"seq": 2, "type": "StepCo')
    assert repo.get("GH-1-coder-1").status is RunStatus.RUNNING
    log.write_text("garbage\n" + log.read_text())
    with pytest.raises(DomainError, match="corrupt"):
        repo.get("GH-1-coder-1")
    with pytest.raises(DomainError):
        repo.log("../escape")


def test_gates_share_the_run_log(tmp_path: Path) -> None:
    gates = FileGateRepository(tmp_path)
    assert gates.next_gate_id("GH-1-coder-1") == "GH-1-coder-1.gate1"
    gate = Gate.request("GH-1-coder-1.gate1", "GH-1-coder-1", "GH-1", "coder", "write", "write_file a")
    gates.save(gate)
    assert gates.next_gate_id("GH-1-coder-1") == "GH-1-coder-1.gate2"
    assert [g.gate_id for g in gates.pending()] == ["GH-1-coder-1.gate1"]
    gate = gates.get("GH-1-coder-1.gate1")
    gate.approve(Approval("rois", True))
    gates.save(gate)
    assert gates.pending() == [] and gates.get("GH-1-coder-1.gate1").approval == Approval("rois", True)
    with pytest.raises(DomainError):
        gates.get("not-a-gate")


def test_epic_snapshot_round_trip(tmp_path: Path) -> None:
    repo = FileEpicRepository(tmp_path)
    epic = Epic("develop-tiket-gh-1", "develop-tiket")
    epic.add_ticket(TicketId("GH-1"), "Fix login")
    epic.ticket("GH-1").handoffs.append(
        Handoff(TicketId("GH-1"), "spv", "rencana", HandoffStatus.READY, "s", outputs={"plan": "x"}, next_role="coder")
    )
    epic.await_gate("GH-1", "g.gate1")
    repo.save(epic)
    again = repo.get("develop-tiket-gh-1")
    assert again.ticket("GH-1").handoffs[0].outputs == {"plan": "x"}
    assert again.ticket("GH-1").pending_gate == "g.gate1" and [e.epic_id for e in repo.all()] == [epic.epic_id]


def test_real_specs_load() -> None:
    config = load_config(REPO / "config" / "runtime.yaml")
    specs = FileSpecRepository(REPO, config.section("specs"), config.section("flows"), "preamble")
    assert {"spv", "coder", "qa", "release", "validator"} <= set(specs.roles())
    assert "SPV" in specs.roles()["spv"].instructions
    assert specs.flows()["develop-tiket"].steps[-1].role == "release"
    assert "Lokasi" in specs.shared_doc("rules")
    policies = load_policies(config.section("roles"))
    assert policies["reviewer"].scope.write == ()


def test_config_and_spec_errors_are_clear(tmp_path: Path) -> None:
    bad = tmp_path / "c.yaml"
    bad.write_text("version: 1\nspecs: {}\n")
    with pytest.raises(ConfigError, match="missing required sections"):
        load_config(bad)
    bad.write_text("version: 2\n")
    with pytest.raises(ConfigError, match="version"):
        load_config(bad)
    with pytest.raises(ConfigError, match="not found"):
        load_config(tmp_path / "nope.yaml")
    (tmp_path / "agents").mkdir()
    (tmp_path / "agents" / "x.md").write_text("no front matter")
    specs = FileSpecRepository(tmp_path, {}, {"f": {"skill": "s", "steps": [{"role": "x"}]}}, "p")
    with pytest.raises(DomainError, match="front matter"):
        specs.roles()
    with pytest.raises(DomainError, match="'purpose' is required"):
        specs.flows()
    with pytest.raises(DomainError, match="unknown keys"):
        load_policies({"coder": {"tool": []}})
