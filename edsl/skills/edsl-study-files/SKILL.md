---
name: edsl-study-files
description: EDSL object source files and reproducible construction of Survey, ScenarioList, AgentList, ModelList, Jobs, and Results.
tags: [edsl, files, jobs]
---

# Assemble and verify a saved study

An AgentList stores who answers. Import the respondent identifier with `--name-field` and other columns as traits. A ScenarioList stores what they evaluate. Pipe stimulus fields into the question, e.g. `{{ product_description }}`. A field saved in Results may never have appeared in the model prompt.

## Build the assignment

```bash
ep jobs build --survey survey.ep --agents people.ep --scenarios stimuli.ep --pair-agents-scenarios --expect-interviews 24 -o study.ep
ep jobs preview-prompt study.ep choice --interview-index 0
```

The default combines components. Pair aligned files by row, or use `--match-agents-scenarios agent.name owner_id` for a keyed match. Repeat for composite keys. Ambiguous or missing owners fail before saving. `--expect-interviews` checks the per-iteration count. [Assigned stimuli and conditional prompts](references/assigned-stimuli.md).

For treatment schedules, `ep jobs variants` exposes realized `iteration` (zero-based) and `treatment.condition`. Use `--group-by scenario.arm` and repeated `--unique-by` fields to check the protocol. Inspect the prompts at returned interview indices. For run sheets follow `data.commands.list_schedule_fields` or `export_schedule_csv` in `ep inspect study.ep`. Include unassigned people or cases with `--unassigned agent.name --unassigned scenario.case_id`.

## Reuse and compare

| Task | Command or check |
| --- | --- |
| Replace the model panel | `ep run study.ep --models panel.ep --results_description "Transit survey — revised panel" --output results.ep` preserves each entry’s parameters, even for repeated model names. Use `jobs test-case --responses` for new rehearsal replies. |
| Extract a saved component | `ep jobs extract study.ep agents -o staff.ep` includes unassigned agents. Also accepts `survey`, `scenarios` and `models`. |
| Check full definitions, including order | `ep compare approved.ep candidate.ep --require-match` |
| Compare schedules allowing reordering | `ep jobs compare-assignments approved.ep revised.ep --by agent.name --by scenario.ticket --by model.temperature --csv corrections.csv` counts repeated combinations. |
| Recover one revision | `ep log survey.ep`, then `ep inspect survey.ep --ref COMMIT --save fielded.ep` |
| Export model settings in saved order | `ep models export models.ep --column model_name --column service_name --column temperature --output lineup.csv` |

For archived Results, use `ep results check-survey results.ep --against study.ep` and `ep results check-assignments results.ep --against study.ep -n 2` with the intended iteration count. Check answers and recorded prompts separately. A partially failed interview can contain usable answers. See `edsl:edsl-results-validation`.

For Excel types, lookup joins and wide-to-long imports see `edsl:edsl-scenario-lists`. For project layout or model selection see `ep-agent:workflow-file-layout` and `ep-agent:workflow-model-selection`.
