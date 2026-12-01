# Agentic runtime migration plan

Goal: turn this spec-only workflow into a self-contained runtime (`src/agent`) that owns its agent loop and reaches the model only through `ModelPort`. The specs stay the source of truth and are loaded as configuration.

Branch: `develop` (from `main` at `f8b897d`). Release tag: `agentic-1.0`, only when every acceptance criterion holds.

## Progress

| Phase | Status |
|---|---|
| 0 Audit, language, plan | done |
| 1 Domain model | not started |
| 2 Application layer | not started |
| 3 Infrastructure | not started |
| 4 Interface, observability, evals | not started |
| 5 Docs, harness adapter move | not started |

(This table is updated at the end of each phase so work can resume from here.)

## 1. Repository audit

### SPEC — stays as markdown, loaded by the runtime

| Files | What the runtime reads |
|---|---|
| `agents/*.md` (15 roles: spv, planner, validator, reviewer, release, coder, qa, auditor, analis, pdm, product-designer, contract-runner, hoe, eskalasi, pjm) | front matter `name`, `description`, `model` (hint), body = role instructions |
| `skills/{validate-tiket,develop-tiket,rilis-tiket,branch-manager,audit-issue}/SKILL.md` | front matter `name`, `description`, `argument-hint`, body = flow instructions |
| `skills/_shared/{rules,devices,build-release,credentials,report-format}.md` | shared rules, appended to every role's context by reference (only the files a flow step lists) |
| `docs/*.md`, `docs/plans/`, `docs/superpowers/` | human documentation and history; not loaded |

### HARNESS-DEPENDENT — what each depends on and how the runtime replaces it

| File / feature | Depends on | Runtime replacement |
|---|---|---|
| `install.sh` | Claude Code / Codex / Gemini / Cursor / OpenCode config dirs | Not needed by the runtime. Moved to `adapters/claude-code/` (optional), with compatibility symlinks. |
| `hooks/guard.sh` | PreToolUse hook JSON of the harness | `governance` `PermissionPolicy` + tool adapters (path scope, command allowlist, deny by default). Guard moved to `adapters/claude-code/`, symlink kept so installed hooks keep working. |
| `templates/agent-instructions.md`, `templates/opencode-guard.js` | `CLAUDE.md`/`AGENTS.md`, OpenCode plugin API | Not needed; moved to `adapters/claude-code/`. |
| Slash commands (`/validate-tiket …`, `$ARGUMENTS`) in `skills/*/SKILL.md` | harness skill invocation | `agent run --flow <skill> --ticket <KODE>`; the skill body is passed to the role as instructions. |
| Subagents / teammates (`tool Agent`, `subagent_type`, `SendMessage`, Orca panels) in `rules.md` → Orkestrasi, `agents/spv.md` | Claude Code agent teams + Orca | `workflow` orchestration dispatches roles **sequentially** per `SkillFlow`; each role gets only its context. Parallel agents are a known gap. |
| `model: opus / sonnet / haiku / claude-fable-5-2` in role front matter | Claude Code model aliases | Read as a hint only; the model comes from `config/runtime.yaml` (`provider.model`, optional `roles.<r>.model`). |
| `tools:` front matter (Claude tool names) | Claude Code tools | Runtime tools (`read_file`, `list_dir`, `search_text`, `write_file`, `run_command`, `ticket_read`, `ticket_update`, `submit_handoff`) granted per role in `config/runtime.yaml`. |
| `mcp__claude_ai_Atlassian__*`, `mcp__claude_ai_Claude_Docs__*` | MCP connectors | `TicketPlatformPort` / `DocsPlatformPort` with local file adapters. Real platforms are a known gap. |
| `bin/audit-mode.sh` | Claude session pid, `--parent-session-id` | Audit roles get a read-only `PermissionPolicy`. Script stays for the harness path. |
| Memory project (`MEMORY.md`) | Claude Code memory | `config/runtime.yaml` (`tickets`, `docs` sections) + the workspace. |
| `bin/*.sh` device/build scripts, `launchd/` | macOS tools, not a harness | Unchanged. Reachable through `run_command` only if a role's allowlist names them. |

### MISSING — required by the runtime, absent from the repo

| Missing | Added as |
|---|---|
| Machine-readable flows (role order per command) | `config/runtime.yaml` → `flows` (steps reference spec roles/skills; validated at startup) |
| Machine-readable per-role permissions | `config/runtime.yaml` → `roles.<r>.policy` (derived from the "Tidak boleh" sections) |
| Gate catalog | `config/runtime.yaml` → `gates` (from "Selalu berhenti dan tanya") |
| Handoff schema | `workflow.domain.Handoff` + `submit_handoff` tool schema |
| Provider/model/limits config | `config/runtime.yaml` → `provider`, `limits`, `pricing`, `network` |
| Local ticket and docs stores | file adapters under the workspace (`.agent/tickets`, `docs/tickets/<KODE>/`) |
| Python packaging, tests, CI | `pyproject.toml`, `tests/py/`, `evals/`, `.github/workflows/ci.yml` |

## 2. Extracted from the specs

**Roles:** management — SPV, Planner, Validator, Reviewer, Release; development — Coder, QA; validation team (read-only) — PdM, Product Designer, Contract Runner, HoE, Spesialis eskalasi, PjM; audit — Auditor, Analis.

**Flows (first role list; internal skills from the design doc are still "usulan"):**

| Flow | Steps (role → handoff) |
|---|---|
| `validate-tiket` | validator → laporan validasi (Layak / Layak dengan catatan / Tidak layak) |
| `develop-tiket` | spv → rencana; coder → perubahan kode; reviewer → hasil review; qa → laporan uji; release → ringkasan + PR (gate) |
| `rilis-tiket` | release → tindakan per feedback QA (gate) |
| `branch-manager` | release → laporan rilis + PR rilis (gate) |
| `audit-issue` | auditor → temuan; analis → perbandingan lampiran (read-only) |

**Gates (from `rules.md` → Selalu berhenti dan tanya, plus skill steps):** prod upload, ticket PR merge, hotfix, unclear build number, missing credentials, conflicting hotfix fixes, busy `build:heavy`/device, move to Todo after QA rejection, release Konfirmasi/Tolak, and every write when a role's policy has `write_requires_approval`.

**Handoff artifacts:** brief SPV → Planner, balasan Planner (Siap / Butuh jawaban / Tidak bisa), laporan validasi, rencana + test case, laporan uji, laporan audit, laporan rilis.

**Configured platforms:** the specs record the ticket and docs platform per project (memory). Defaults per spec: ticket platform GitHub Projects, docs platform `docs/` folder. No real platform is configured in this repo, so 1.0 uses local file adapters behind `TicketPlatformPort` and `DocsPlatformPort`.

## 3. Target structure

```
src/agent/
  shared/                       DomainEvent, DomainError, event-log record format
  workflow/{domain,application,infrastructure}
  execution/{domain,application,infrastructure}
  governance/{domain,application,infrastructure}
  integration/infrastructure/   anthropic + scripted model adapters, local ticket/docs adapters, workspace tools
  interfaces/cli/               `agent` command, composition root
config/runtime.yaml             flows, policies, gates, provider, limits
tests/py/                       unit (domain), application (in-memory), infrastructure (tmp dirs)
evals/                          per-role scenarios on the scripted model
```

## 4. Implementation order

1. Phase 1: pure domain per context + unit tests for every invariant.
2. Phase 2: ports, agent loop, orchestration, gates; in-memory adapters + scripted fake model.
3. Phase 3: spec/config loaders, file event log, tools, local platforms, Anthropic adapter.
4. Phase 4: CLI, JSONL observability, evals, CI.
5. Phase 5: docs, move harness files to `adapters/claude-code/`, README, CHANGELOG.

## 5. Risks

- **Moving `hooks/guard.sh` breaks installed hooks** (users' `settings.json` points at `$REPO/hooks/guard.sh`). Mitigation: move, then keep a symlink at the old path; existing shell tests keep running against it.
- **Specs are prose.** Flows and policies in YAML are an interpretation; they can drift from the markdown. Mitigation: `validate-config` checks every referenced role/skill exists; flows cite the skill they come from.
- **Agent writes in dry-run look like success.** Mitigation: tool results say `DRY-RUN` explicitly and the run summary counts simulated writes.
- **Command allowlist is prefix based**, not a sandbox; network egress of allowed commands is not controlled.
- **The Anthropic adapter is not exercised against the live API in CI** (no key, and live evals are out of scope).

## 6. Assumptions

- "Epic" maps to the spec's batch of tickets (`--batch`).
- One `Run` = one role working on one flow step of one ticket.
- Roles run sequentially; `--tim` collapses to sequential steps.
- Writes that need approval pause before execution; on approval the same tool call runs, on rejection the model gets an error result.

## 7. Open questions

1. Should `develop-tiket` include the Planner step (only for `--tim` in the specs)? 1.0 leaves it out of the default flow.
2. Which real ticket/docs platforms come first after 1.0 (GitHub Projects + `docs/` per the spec defaults)?
3. Should gate approvals require a named approver list, or is any CLI user enough? 1.0: any non-empty approver name.
