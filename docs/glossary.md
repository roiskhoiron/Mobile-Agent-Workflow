# Glossary (ubiquitous language)

The specs (`skills/`, `agents/`, `skills/_shared/`) are written in Indonesian. Code uses English names.
This table is the contract between the two: every class or method named here must keep this meaning.
When a spec term changes, update this table and the code in the same commit.

| Code term | Spec term (source) | Context | Meaning |
|---|---|---|---|
| `Epic` | batch tiket, `--batch` (`develop-tiket`, `rules.md` → Workspace & worktree) | workflow | A set of tickets worked on together. Aggregate root; owns its `Ticket`s. |
| `Ticket` / `TicketId` | tiket, `KODE` (`PROJ-123`, `GH-42`) | workflow | One unit of work on the kanban board. Entity inside `Epic`. |
| `TicketStatus` | kolom kanban: Todo, In Progress, Ready To Review, Done | workflow | Board column. Agents never set `DONE` (`rules.md` → Selalu diblokir). |
| `Role` | agen / peran (`agents/<peran>.md`: SPV, Validator, Planner, Coder, Reviewer, QA, Release, …) | workflow | A named agent role. Instructions come from the role's spec file. |
| `Skill` | skill (`skills/<nama>/SKILL.md`) | workflow | Instructions for one command. Loaded from the spec, never copied into code. |
| `SkillFlow` / `FlowStep` | perintah / skill flow (`/validate-tiket`, `/develop-tiket`, `/rilis-tiket`, `/branch-manager`, `/audit-issue`) | workflow | Ordered role steps that carry one ticket through one command. Defined in `config/runtime.yaml`, referencing spec roles and skills. |
| `Handoff` | serah-terima: brief SPV → Planner, balasan Planner (Siap / Butuh jawaban / Tidak bisa), laporan validasi, rencana, laporan uji (`agents/planner.md`, `report-format.md`) | workflow | The artifact a role hands to the next role: inputs, outputs, status, next role. |
| `HandoffStatus` | Siap / Butuh jawaban / Tidak bisa | workflow | `READY`, `NEEDS_ANSWER`, `CANNOT`. |
| `Run` / `RunId` | sesi agen untuk satu peran | execution | One role working on one ticket step. Aggregate root; owns `Step`s. Persisted as an event log. |
| `Step` | langkah | execution | One model turn or one tool execution inside a `Run`. |
| `ToolCall` / `ToolResult` | pemanggilan alat (Bash, Edit, …) | execution | A request from the model to use a tool, and what came back. Tool output is untrusted data. |
| `TokenBudget` | batas biaya / jatah | execution | Tokens a run may spend. |
| `StopReason` | kapan agen berhenti | execution | `completed`, `max_steps`, `token_budget`, `gate_pending`, `policy_denied`, `fatal_error`. |
| `PermissionPolicy` | pagar, "Tidak boleh" per peran (`rules.md` → Tim dan model, `agents/*.md`) | governance | Deny by default. Per role: allowed tools, path scope, command allowlist, write-requires-approval. |
| `PathScope` | batas file, worktree tiket (`rules.md` → Workspace & worktree) | governance | Where a role may read and write, relative to the workspace. |
| `Gate` | "Selalu berhenti dan tanya" (`rules.md`) | governance | A pause that only a human can resolve. |
| `Approval` | izin user ("ya", Konfirmasi / Tolak) | governance | The human decision on a `Gate`: approved or rejected, by whom, when. |
| `TicketPlatform` | platform tiket (`rules.md` → Platform tiket) | integration | Where tickets live. 1.0 ships a local file adapter. |
| `DocsPlatform` | platform dokumentasi (`rules.md` → Platform dokumentasi) | integration | Where reports and handoffs are written. Default `docs/` (spec), local file adapter. |
| `ModelPort` | — (the model) | execution | The only way the runtime reaches a model. Provider is swappable. |
| `WorkspaceTools` | repo project / worktree | integration | The tools, bound to the workspace directory. Nothing outside it is read or written. |
| `dry-run` | — | interfaces | Default for every write. Writes are described, not performed, until `--apply`. |
