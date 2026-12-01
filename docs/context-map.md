# Context map

```mermaid
flowchart LR
  CLI["interfaces/cli<br/>composition root"] --> WF
  CLI --> EX
  CLI --> GOV
  WF["workflow (core)<br/>Epic, Ticket, Role, SkillFlow, Skill, Handoff"] -->|"RoleRunner port<br/>(customer/supplier)"| EX["execution (supporting)<br/>Run, Step, ToolCall, Budget, StopReason"]
  EX -->|"PermissionCheck / GateDesk ports<br/>(conformist to governance)"| GOV["governance (supporting)<br/>PermissionPolicy, Gate, Approval"]
  INT["integration (generic)<br/>model, tickets, docs, files, git"] -. "implements ports (ACL)" .-> EX
  INT -. "implements ports (ACL)" .-> WF
  SPECS[("specs: agents/, skills/<br/>config/runtime.yaml")] -. "loaded as config" .-> WF
```

| Relationship | Kind | How they talk |
|---|---|---|
| workflow → execution | Customer / supplier | workflow's `RoleRunner` port; the adapter calls execution application use cases. workflow never imports execution's domain. |
| execution → governance | Conformist | execution asks `PermissionCheck` and `GateDesk` (ports in execution); governance application implements them. Decisions come back as plain values. |
| governance → execution | Published language (events) | `GateRequested`, `GateApproved`, `GateRejected` are written to the run's event log; execution reads gate state through `GateDesk`. |
| integration → all | Anti-corruption layer | Adapters translate provider/platform shapes (Anthropic SDK, files) into port types. SDK types never leave `integration/infrastructure`. |
| specs → workflow | Open host (config) | Roles and skills are read from markdown front matter + body; flows, policies and gates from `config/runtime.yaml`. |

Shared kernel (`agent/shared`): the `DomainEvent` base, the `DomainError` base, and the append-only event log file format. Nothing else.

Dependency rule (checked by import-linter): `interfaces → application → domain`; `infrastructure → application`; a context's application may call another context's application, never its domain.
