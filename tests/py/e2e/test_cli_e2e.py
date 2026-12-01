"""Acceptance: one full flow end to end in dry-run with the scripted model, through the CLI:
run -> pause at a gate -> approve -> resume -> Ready To Review. Plus status, logs and validate-config."""

import json
import shutil
from pathlib import Path

import pytest
import yaml

from agent.interfaces.cli.main import main

REPO = Path(__file__).resolve().parents[3]


@pytest.fixture
def setup(tmp_path: Path) -> Path:
    raw = yaml.safe_load((REPO / "config" / "runtime.yaml").read_text())
    raw["specs"] = {k: str(REPO / v) for k, v in raw["specs"].items()}
    raw["workspace"] = {"root": str(tmp_path / "ws"), "state_dir": ".agent"}
    raw["provider"]["script"] = str(REPO / "examples" / "demo-script.yaml")
    (tmp_path / "ws" / "examples").mkdir(parents=True)
    shutil.copytree(REPO / "examples" / "tickets", tmp_path / "tickets")
    cfg = tmp_path / "config" / "runtime.yaml"
    cfg.parent.mkdir()
    cfg.write_text(yaml.safe_dump(raw))
    return cfg


def cli(cfg: Path, *args: str) -> int:
    return main(["--config", str(cfg), *args])


def test_full_flow_dry_run(setup: Path, capsys: pytest.CaptureFixture[str]) -> None:
    tickets = str(setup.parent.parent / "tickets")
    assert cli(setup, "validate-config") == 0
    assert "validate-config: OK" in capsys.readouterr().out

    run = ["run", "--flow", "develop-tiket", "--ticket", "DEMO-1", "--provider", "scripted", "--tickets-dir", tickets]
    assert cli(setup, *run) == 0
    out = capsys.readouterr().out
    assert "mode: DRY-RUN" in out and "state=paused" in out
    gate = out.split("GATE ", 1)[1].split(":", 1)[0]
    run_id = gate.rsplit(".gate", 1)[0]

    assert cli(setup, "approve", gate, "--by", "rois", "--note", "looks fine") == 0
    capsys.readouterr()
    assert cli(setup, "resume", run_id, "--provider", "scripted", "--tickets-dir", tickets) == 0
    out = capsys.readouterr().out
    assert "state=finished" in out and "status=ready_to_review" in out
    # dry-run: nothing written to the workspace, nothing moved on the board
    assert not (setup.parent.parent / "ws" / "examples" / "demo-app").exists()
    assert "status: in_progress" in (setup.parent.parent / "tickets" / "DEMO-1.md").read_text()

    assert cli(setup, "logs", run_id) == 0
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    steps = [r for r in lines if r.get("event") == "StepCompleted"]
    assert {"run_id", "role", "tool", "input_summary", "output_summary", "duration_ms", "cost_usd"} <= set(steps[0])
    assert any(str(r.get("output_summary", "")).startswith("DRY-RUN") for r in steps)
    assert lines[-1]["summary"]["status"] == "completed"

    assert cli(setup, "--json", "status") == 0
    assert "pending gates: 0" in capsys.readouterr().out


def test_errors_are_reported_not_raised(setup: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli(setup, "approve", "nope.gate1", "--by", "x") == 2
    assert "no gate" in capsys.readouterr().err
    assert cli(setup, "run", "--flow", "nope", "--ticket", "DEMO-1", "--provider", "scripted") == 2
