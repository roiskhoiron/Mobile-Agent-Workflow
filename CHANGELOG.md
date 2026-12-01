# Changelog

## agentic-1.0 — 2026-12-01

The workflow specs can now run on an owned runtime instead of a coding-agent harness. The model is reached
only through an API port; the specs stay the source of truth and are loaded as configuration.

### Added
- `src/agent`: Python 3.11+ runtime with Domain-Driven Design. Bounded contexts `workflow` (Epic, Ticket,
  Role, SkillFlow, Skill, Handoff), `execution` (Run, Step, ToolCall, TokenBudget, StopReason), `governance`
  (PermissionPolicy, Gate, Approval) and `integration` (adapters). Layer and context rules are enforced by
  import-linter.
- A hand-written agent loop: model → tool use → policy check → execute → tool result → event, until a stop
  reason (completed, max_steps, token_budget, gate_pending, policy_denied, fatal_error); context trimming
  near the limit, recorded as an event.
- Append-only JSONL event log per run (`.agent/runs/<run_id>/events.jsonl`); run state, gates, resume and
  observability are derived from it. Resume after a gate decision or a crash.
- Deny-by-default permissions per role, workspace path scope (no traversal, `.git`/`.agent` never
  writable), command allowlists with gated commands, write-requires-approval, gated tools.
- Gates: pause before approved writes, after `retry_limit` failed attempts, and on `needs_answer`
  handoffs. `agent approve|reject` + `agent resume`.
- Tools: `read_file`, `list_dir`, `search_text`, `write_file`, `run_command`, `ticket_read`,
  `ticket_update`, `submit_handoff`, each with a JSON schema, redaction and truncation.
- `config/runtime.yaml`: flows per command, per-role policies, gate catalog, provider, limits, pricing,
  network allowlist. `agent validate-config` cross-checks it against `agents/` and `skills/`.
- Anthropic model adapter (retries on transient errors only, server-side refusal fallback, network
  allowlist, key from the environment) and a scripted model adapter for demos and evals.
- Local file adapters for the ticket platform and the docs platform (`docs/tickets/<KODE>/`).
- CLI `agent`: `run`, `resume`, `approve`, `reject`, `status`, `logs`, `eval`, `validate-config`; dry-run by
  default, `--apply` to write. JSON lines per step with tokens, duration and a cost estimate.
- Evals per role (`evals/`), Python tests (`tests/py/`), CI (`.github/workflows/ci.yml`).
- Docs: `docs/runtime.md`, `docs/glossary.md`, `docs/context-map.md`, `docs/known-gaps.md`,
  `docs/agentic-migration-plan.md`.

### Changed
- Harness-specific files moved to `adapters/claude-code/` (optional): `install.sh`, `hooks/guard.sh`,
  `templates/agent-instructions.md`, `templates/opencode-guard.js`. Symlinks at the old paths keep existing
  installations and hooks working.

### Fixed
- `search_text` no longer reads through a symlink that points outside the workspace.
- Allowlisted commands can no longer write or leave the workspace through their arguments
  (`git log --output=/tmp/x`, absolute paths, `..`).
- A run that crossed its token budget stops before running the tools of that last model turn.
- `agents/product-designer.md`: front matter was not valid YAML (unquoted `: ` in the description).
