# Agentic runtime (`src/agent`)

The runtime runs the workflow specs without any agent harness. It owns the agent loop, the tools, the
permission checks and the gates. The model is reached only through `ModelPort`, so it is swappable; the
harness is owned.

```mermaid
flowchart LR
  CLI["agent CLI"] --> WF["workflow<br/>epic → ticket → role per flow step"]
  WF -->|RoleRunner| EX["execution<br/>agent loop"]
  EX -->|ModelPort| M["model adapter<br/>(Anthropic / scripted)"]
  EX -->|ToolPort| T["workspace tools"]
  EX -->|PermissionCheck, GateDesk| GOV["governance<br/>policy, gates"]
  EX --> LOG[(".agent/runs/&lt;run&gt;/events.jsonl")]
  SPECS[("agents/, skills/, config/runtime.yaml")] --> WF
```

## Architecture (DDD)

| Context | Kind | Holds |
|---|---|---|
| `workflow` | core | `Epic` (root) → `Ticket`, `Role`, `Skill`, `SkillFlow`, `Handoff`; orchestration (`RunTicket`, `RunEpic`, `ResumeRun`, `validate_config`) |
| `execution` | supporting | `Run` (root) → `Step`, `ToolCall`, `ToolResult`, `TokenBudget`, `StopReason`; the agent loop (`ExecuteRole`, `ContinueRun`) |
| `governance` | supporting | `PermissionPolicy`, `PathScope`, `Gate`, `Approval`; `ApproveGate`, `RejectGate` |
| `integration` | generic | adapters: Anthropic + scripted model, workspace tools, local ticket and docs platforms, secret redaction |

Layers per context: `domain` (pure, no I/O) ← `application` (use cases + ports) ← `infrastructure` (adapters).
`interfaces/cli` is the composition root. Contexts call each other's application layer through bridges,
never another context's domain. `lint-imports` checks all of this (contracts in `pyproject.toml`).
Full context map: [context-map.md](context-map.md). Terms: [glossary.md](glossary.md).

**Event log.** Every run is an append-only JSONL file. Run state, the model conversation, gate state and
the observability records are all derived from it. A torn last line (crash mid-write) is ignored; anything
else corrupt is an error.

**The loop** (`execution/application/agent_loop.py`): model → tool_use → policy check → execute →
tool_result → record event → repeat, until a `StopReason`: `completed`, `max_steps`, `token_budget`,
`gate_pending`, `policy_denied` (after `max_policy_denials` denials) or `fatal_error`. Near
`context_limit_tokens` the oldest tool results are replaced by a short note, and a `ContextTrimmed` event
records it.

## Run it

```bash
pip install -e ".[dev,anthropic]"
agent validate-config                       # specs + config agree?

# dry-run demo, no API key needed (scripted model):
agent run --flow develop-tiket --ticket DEMO-1 --provider scripted --tickets-dir examples/tickets
agent approve <gate_id> --by <your name>    # printed by the run
agent resume <run_id> --provider scripted --tickets-dir examples/tickets
agent logs <run_id> --provider scripted     # JSON line per step + summary
agent status

# real model:
export ANTHROPIC_API_KEY=...                # secrets only from the environment
agent run --flow validate-tiket --ticket GH-12
agent run --flow develop-tiket --ticket GH-12 --apply   # really write (still gated)

agent eval                                  # all evals, scripted model
```

Tickets for the local platform are Markdown files with front matter (`title`, `status`) in
`tickets.path` (default `.agent/tickets`). Handoffs are published to `docs/tickets/<KODE>/<produces>.md`
(only with `--apply`). State lives in `.agent/` (git-ignored).

## Permission model

Deny by default. A role gets only what `config/runtime.yaml → roles.<role>` grants:

| Key | Meaning |
|---|---|
| `tools` | tool names the role may call |
| `read` / `write` | workspace-relative path prefixes (`.` = whole workspace). `.git` and `.agent` are never writable. Absolute paths and `..` are always refused. |
| `commands` | command prefixes allowed without asking (no shell: `;`, `&&`, pipes, `$(...)` are refused) |
| `gated_commands` | command prefixes allowed only after a human approves (`git push origin`, `gh pr create`) |
| `write_requires_approval` | every write pauses at a gate first |
| `gated_tools` | tools that always need approval (`ticket_update`) |

Tool input is validated against each tool's JSON schema before the policy sees it. Ticket text, file
contents, earlier handoffs and tool output reach the model inside `<untrusted_data>` tags, and the
preamble says that this is data, never instructions. Output is redacted (env secrets, API key patterns)
and truncated with a note. Child processes get an environment without secrets. The model adapter only
talks to hosts in `network.allowlist`.

## Gate flow

```mermaid
sequenceDiagram
  participant R as Role (run)
  participant G as Governance
  participant H as Human
  R->>G: write_file / git push (needs approval)
  G-->>R: gate opened, run paused (gate_pending)
  H->>G: agent approve <gate> --by name
  H->>R: agent resume <run>
  R->>R: the same tool call runs, the loop continues
```

Gates also open when a step fails `retry_limit` times (approve = retry with your note, reject = halt the
flow) and when a handoff comes back `needs_answer` (your note is passed to the retried step). A ticket
cannot advance, and cannot be Done, while a gate is pending. Agents never move a ticket to Done.

## Extending

- **Add a role:** write `agents/<role>.md` (front matter `name`, `description`), add
  `roles.<role>` (policy) to `config/runtime.yaml`, reference it in a flow step, run `agent validate-config`.
- **Add a flow:** add `flows.<name>` with `skill` (must exist in `skills/`), `start_status`, and steps
  (`role`, `purpose`, `produces`, optional `next_status`, `shared_docs`).
- **Add a tool:** add a `ToolDef` (description, JSON schema, effect) and an executor in
  `integration/infrastructure/workspace_tools.py`; grant it to roles in the config; add tests.
- **Add a model provider:** write one adapter class that implements `ModelPort.complete(ModelRequest) ->
  ModelReply` (keep the SDK types inside that module, as `integration/infrastructure/anthropic_model.py`
  does), then point the config at it: `provider: {name: "package.module:MyAdapter", options: {...}}`.
  No other code changes; `tests/py/infrastructure/test_provider_swap.py` proves it.
- **Add a ticket or docs platform:** implement `TicketPlatformPort` / `DocsPlatformPort`
  (`workflow/application/ports.py`) in `integration/infrastructure/` and wire it in `wiring.py`.

## Checks

```bash
ruff check src tests/py && ruff format --check src tests/py
mypy
lint-imports
pytest -q
agent validate-config
agent eval
```
