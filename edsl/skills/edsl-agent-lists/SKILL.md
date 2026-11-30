---
name: edsl-agent-lists
description: Build, import, validate, and save EDSL AgentLists from Python data or tabular files.
tags: [edsl, reference]
---

# EDSL AgentList

Use `AgentList` to represent respondent personas or other agents in EDSL. Construct from `Agent` instances or use `ep agents create` for CSV and Excel inputs. Pass shared interview directions with `--instructions`, using inline text or a UTF-8 file. For a panel with a requested speaking style, check `respondent_instructions.custom_count` in the creation receipt. Each person’s traits can describe their circumstances. See the [construction guide](references/construction.md).

`name` is reserved by `Agent`: pass it as `Agent(name=..., traits={...})`, not inside `traits`. For tabular data, use the `--name-field` option when a column supplies names. Save durable objects with `agent_list.git.save('agents.ep')` and load with `AgentList.git.load(...)`.

To check respondent instructions and trait definitions in a saved panel, run `ep inspect panel.ep --sample 5`. Each sampled agent shows the effective instruction, its source, and the codebook. With a partial sample, `panel_variation.varying_fields` reports differences across the entire panel. Use the returned `inspect_all` arguments when you need the remaining records.

Use `ep agents create --help` and `ep agents transform --help` for the installed CLI options. Related EDSL bundles: `edsl:edsl-scenario-lists`, `edsl:edsl-study-files`.

To check a saved respondent list for missing or shared invitation addresses, use `ep agents check-contacts --help`. It also accepts Jobs containing a roster.
