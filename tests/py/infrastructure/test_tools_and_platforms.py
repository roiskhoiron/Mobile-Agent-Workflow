import subprocess
from pathlib import Path

import pytest

from agent.execution.application.ports import ToolContext
from agent.execution.domain.values import ToolCall
from agent.integration.infrastructure.local_platforms import LocalDocsPlatform, LocalTicketPlatform
from agent.integration.infrastructure.security import Redactor, scrubbed_env
from agent.integration.infrastructure.workspace_tools import WorkspaceTools
from agent.shared.kernel import DomainError

DRY = ToolContext("run-1", "GH-1", "coder", dry_run=True)
APPLY = ToolContext("run-1", "GH-1", "coder", dry_run=False)


@pytest.fixture
def ws(tmp_path: Path) -> Path:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("print('hello')\nTODO: fix\n")
    (tmp_path / "tickets").mkdir()
    (tmp_path / "tickets" / "GH-1.md").write_text("---\ntitle: Fix login\nstatus: in_progress\n---\nLogin fails.\n")
    return tmp_path


def tools(ws: Path, **kw: object) -> WorkspaceTools:
    return WorkspaceTools(ws, LocalTicketPlatform(ws / "tickets"), redactor=Redactor({}), **kw)  # type: ignore[arg-type]


def run(t: WorkspaceTools, name: str, ctx: ToolContext = DRY, **args: object) -> str:
    return t.execute(ToolCall("c1", name, args), ctx).content


def test_schema_validation_and_unknown_tools(ws: Path) -> None:
    t = tools(ws)
    with pytest.raises(ValueError, match="unknown tool"):
        t.describe(ToolCall("c", "rm", {}))
    with pytest.raises(ValueError, match="invalid input for read_file"):
        t.describe(ToolCall("c", "read_file", {"path": "a", "extra": 1}))
    with pytest.raises(ValueError, match="status"):
        t.describe(ToolCall("c", "ticket_update", {"ticket_id": "GH-1", "status": "done", "comment": "x"}))
    effect = t.describe(ToolCall("c", "write_file", {"path": "src/b.py", "content": "x"}))
    assert (effect.effect, effect.paths) == ("write", ("src/b.py",))


def test_read_list_search(ws: Path) -> None:
    t = tools(ws)
    assert "hello" in run(t, "read_file", path="src/a.py")
    assert run(t, "list_dir", path=".").splitlines()[:2] == ["src/", "tickets/"]
    assert run(t, "search_text", pattern="TODO", path=".") == "src/a.py:2: TODO: fix"


def test_path_traversal_and_symlink_escape_are_blocked(ws: Path, tmp_path_factory: pytest.TempPathFactory) -> None:
    outside = tmp_path_factory.mktemp("outside")
    (outside / "secret.txt").write_text("s3cret")
    (ws / "link").symlink_to(outside)
    t = tools(ws)
    for path in ("../x", "/etc/passwd", "link/secret.txt"):
        with pytest.raises(PermissionError):
            run(t, "read_file", path=path)
    for path in (".git/config", ".agent/runs/x"):
        with pytest.raises(PermissionError, match="never allowed"):
            run(t, "write_file", APPLY, path=path, content="x")


def test_write_is_simulated_in_dry_run(ws: Path) -> None:
    t = tools(ws)
    assert run(t, "write_file", path="src/b.py", content="x").startswith("DRY-RUN: would create src/b.py")
    assert not (ws / "src" / "b.py").exists()
    assert run(t, "write_file", APPLY, path="src/b.py", content="x") == "wrote src/b.py (1 chars, create)"
    assert (ws / "src" / "b.py").read_text() == "x"


def test_commands_no_shell_dry_run_and_readonly(ws: Path) -> None:
    subprocess.run(["git", "init", "-q", str(ws)], check=True)
    t = tools(ws, readonly_commands=("git status",))
    assert run(t, "run_command", command="git add .").startswith("DRY-RUN: would run")
    out = run(t, "run_command", command="git status --short")
    assert out.startswith("exit code 0")
    assert "command not found" in run(t, "run_command", APPLY, command="no-such-binary-xyz")


def test_output_is_truncated_and_says_so(ws: Path) -> None:
    (ws / "big.txt").write_text("x" * 5000)
    result = tools(ws, max_output_chars=100).execute(ToolCall("c", "read_file", {"path": "big.txt"}), DRY)
    assert result.truncated and "showing the first 100 of 5000 characters" in result.content


def test_secrets_are_redacted(ws: Path) -> None:
    (ws / "env.txt").write_text("key=sk-ant-abcdefghijklmnop token=hunter2hunter2 ghp_" + "a" * 30)
    t = WorkspaceTools(ws, LocalTicketPlatform(ws / "tickets"), redactor=Redactor({"MY_TOKEN": "hunter2hunter2"}))
    out = run(t, "read_file", path="env.txt")
    assert "sk-ant" not in out and "hunter2" not in out and "ghp_" not in out and out.count("[REDACTED]") == 3
    assert scrubbed_env({"MY_TOKEN": "x", "HOME": "/h", "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "k"}) == {
        "HOME": "/h"
    }


def test_local_tickets(ws: Path) -> None:
    tickets = LocalTicketPlatform(ws / "tickets")
    assert tickets.fetch("GH-1").status == "in_progress"
    assert tickets.set_status("GH-1", "ready_to_review", "done", dry_run=True).startswith("DRY-RUN")
    assert tickets.fetch("GH-1").status == "in_progress"
    tickets.set_status("GH-1", "ready_to_review", "release ok", dry_run=False)
    assert tickets.fetch("GH-1").status == "ready_to_review"
    with pytest.raises(DomainError, match="cannot move"):
        tickets.set_status("GH-1", "done", "x", dry_run=False)
    with pytest.raises(DomainError):
        tickets.fetch("../x")
    t = tools(ws)
    assert "Fix login" in run(t, "ticket_read", ticket_id="GH-1")


def test_local_docs(ws: Path) -> None:
    docs = LocalDocsPlatform(ws, "docs")
    assert docs.publish("GH-1", "rencana", "# plan", dry_run=True).startswith("DRY-RUN: would write docs/tickets/GH-1")
    assert not (ws / "docs").exists()
    assert docs.publish("GH-1", "rencana", "# plan", dry_run=False) == "docs/tickets/GH-1/rencana.md"
    with pytest.raises(DomainError):
        docs.publish("GH-1", "../x", "", dry_run=False)


def test_search_does_not_follow_symlinked_files_out_of_the_workspace(
    ws: Path, tmp_path_factory: pytest.TempPathFactory
) -> None:
    outside = tmp_path_factory.mktemp("outside")
    (outside / "secret.txt").write_text("TOPSECRET-VALUE\n")
    (ws / "src" / "leak.txt").symlink_to(outside / "secret.txt")
    (ws / "linkdir").symlink_to(outside)
    out = run(tools(ws), "search_text", pattern="TOPSECRET", path=".")
    assert "TOPSECRET" not in out and out == "(no matches)"
