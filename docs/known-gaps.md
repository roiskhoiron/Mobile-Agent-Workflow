# Known gaps (agentic-1.0)

What 1.0 does not do, and why. Each item is a candidate next step.

## Out of scope for 1.0 (by decision)

| Gap | Why not now | Next step |
|---|---|---|
| **Evals against a live model** | Costs money per run and needs a key in CI; 1.0 evals check the harness (policy, gates, budgets, resume) with a scripted model. | A small live suite per role behind a manual workflow, with a budget and recorded transcripts. |
| **Model routing** (per-role models, the specs' `model:` hints such as Fable for Planner) | One provider/model per process keeps cost and behaviour predictable. Role front matter `model:` is read but ignored. | `roles.<r>.model` in config, passed in `ModelRequest`; routing in the adapter. |
| **Vector retrieval** over specs and code | Roles get the specs they need verbatim; repo search is `search_text`. | Index specs + code, add a `search_semantic` tool. |
| **Parallel agents** (the specs' `--tim` mode with teammates, several coders, Orca panels) | The loop is sequential by design in 1.0. `--tim` collapses to one role per step. | Run independent steps/tickets concurrently with per-run locks on files and devices. |

## Not implemented yet

- **Real ticket and docs platforms.** Only local file adapters ship. The specs' defaults (GitHub Projects,
  `docs/` + git push of the report branch), Jira, GitLab, Claude Docs, Confluence and Notion are not wired.
  Config refuses anything but `adapter: local`.
- **Git integration as a port.** Branches, worktrees, pushes and PRs happen only through allowlisted
  `run_command` calls (gated where they write). The specs' worktree rules (`rules.md` → Workspace &
  worktree) are not enforced by the runtime; the Claude Code guard (`adapters/claude-code/hooks/guard.sh`)
  still enforces them for that harness.
- **Devices, builds and uploads.** Maestro/XCUITest, `device-lock`, Firebase/TestFlight steps from the
  specs are reachable only as allowlisted commands; device locking and build queueing are not modelled.
- **Flows are a first interpretation.** The prose specs have more branches (validasi ulang, `--batch` vs
  `--separate`, `--uat`, revert PRs in `/branch-manager`) than the linear flows in `config/runtime.yaml`.
  The design doc's internal skill sets (`/setup-board`, `/write-report`, …) are still marked "usulan" there.
- **Planner step.** The specs call the Planner only in `--tim` mode; the default `develop-tiket` flow
  leaves it out.
- **Cost estimate** uses the pricing of `provider.model` (or `scripted`) at the time you run `logs` /
  `status`; the run log does not record which model served each turn.
- **Context budget** uses a 4-characters-per-token estimate and drops whole old tool results; it does not
  summarize them with the model and does not use the provider's token counting.
- **Approvals** accept any non-empty approver name (except the requesting role's name); there is no
  approver list or authentication.
- **Network allowlist** covers the model adapter only. Commands that are allowed to run (e.g. `git fetch`)
  can reach the network; there is no sandbox.
- **Command allowlist** is prefix based on split words. It blocks shell metacharacters, absolute/home
  paths, `..`, and a list of options known to write files or run programs (`--output`, `--ext-diff`,
  `--exec`, `--no-index`, `--git-dir`, ...). It does not understand every flag of every command, so
  keep allowlists short and put anything that writes under `gated_commands`.
- **Mid-tool crashes** are handled at-least-once: a tool call that was executing when the process died
  runs again on resume. Writes are idempotent; commands may not be.
- **Anthropic adapter** is tested offline (fake client, real SDK error classes) but not against the live
  API in CI. It is non-streaming with `max_tokens` 16000; long outputs would need streaming.
- **`bin/audit-mode.sh` and the shell tests** stay where they are: they are tools of the Claude Code path
  and of macOS, and several shell tests need macOS (they fail on Linux CI, which is why CI runs only the
  Python checks).

## Harness path still supported

`adapters/claude-code/` keeps the Claude Code / Codex / Gemini / Cursor / OpenCode installer, the guard
hook and the templates. It is optional: the runtime does not use it. Symlinks at the old paths
(`install.sh`, `hooks/guard.sh`, `templates/*`) keep existing installations working.
