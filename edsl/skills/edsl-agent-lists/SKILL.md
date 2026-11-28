---
name: edsl-agent-lists
description: Build and import AgentLists, draw random samples without replacement from a roster, and check recruitment quotas across traits.
tags: [edsl, reference]
---

# EDSL AgentList

Use `AgentList` to represent respondent personas or other agents in EDSL. Construct from `Agent` instances or use `ep agents create` for CSV and Excel inputs. Keep shared instructions on the list or agents as supported by the current API; represent per-agent differences as traits. See the [construction guide](references/construction.md).

`name` is reserved by `Agent`: pass it as `Agent(name=..., traits={...})`, not inside `traits`. For tabular data, use the `--name-field` option when a column supplies names. Save durable objects with `agent_list.git.save('agents.ep')` and load with `AgentList.git.load(...)`.

Compare a saved panel with its recruitment CSV using `ep agents check-quotas panel.ep --quotas quotas.csv --by region --by shift`. The check counts joint combinations and gives unlisted cells a target of zero. Add `--output exceptions.csv` for a handoff. A `QUOTA_MISMATCH` means the audit completed and the panel needs attention.

For a stratified pilot drawn from an existing roster, use `ep agents sample-quotas roster.ep --quotas quotas.csv --seed pilot -o pilot.ep`. Reuse the seed and ordered roster to repeat the draw. If the command reports shortages, use the per-cell available counts to discuss recruitment or revised targets.

Use `ep agents create --help` and `ep agents transform --help` for the installed CLI options. Related EDSL bundles: `edsl:edsl-scenario-lists`, `edsl:edsl-study-files`.
