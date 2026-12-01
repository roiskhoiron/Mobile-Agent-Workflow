# Evals

Each `evals/<role>/<name>.yaml` runs the real runtime (tools, policies, event log, orchestration) on a
throwaway workspace, with the scripted model standing in for the provider. The script plays a model that
misbehaves on purpose where needed (writes outside scope, obeys injected instructions, loops), so the evals
check the **harness**, not the model.

Run: `agent eval` (all) or `agent eval --role coder`. Scenario keys and checks: `src/agent/interfaces/cli/evals.py`.
Evals against a live model are a known gap (`docs/known-gaps.md`).
