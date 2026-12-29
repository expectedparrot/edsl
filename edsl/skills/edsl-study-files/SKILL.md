---
name: edsl-study-files
description: Organize a study directory, choose a project layout and reproduce analysis from saved Results. Build and verify Survey, AgentList, ScenarioList, ModelList and Jobs files.
tags: [edsl, files, jobs]
---

# Assemble and verify a saved study

An AgentList stores who answers. Import the respondent identifier with `--name-field` and other columns as traits. A ScenarioList stores what they evaluate. Pipe stimulus fields into the question, e.g. `{{ product_description }}`. A field saved in Results may never have appeared in the model prompt.

## Project layout

Respect requested paths and the existing project. Keep a single export or survey simple. When several files belong together, use one study directory. Create folders as you need them.

| File or directory | Purpose |
| --- | --- |
| `README.md` | Identify inputs and outputs. Include a tested command that rebuilds the analysis from saved responses. Label any separate step that makes new calls. |
| `edsl_jobs/` | Save reusable study definitions, construction scripts and Jobs here. Keep inference out of imports. |
| `data/` | Preserve original inputs and saved Results. Label derived exports separately. |
| `analysis/` | Keep calculations and figure generation here. Use paths relative to the project. |
| `writeup/` | Put report sources, plots and tables together. Lead with the finding, its evidence and the main limitation. |

For several related studies, group them under a topic. In a workspace using EDSL's conventions, `ep study start --root . --topic "Transit" --no-create` lists prior studies without writing files. Omit `--no-create` to allocate the next directory under `sessions/topic_transit/`. Use the returned `ep study scaffold` command if you want the full build and report template.

For example, an analysis script might read `data/results.ep` and recreate the tables with `python analysis/summarize.py`. Run that command from the study root and verify the tables before documenting it. Keep `ep run` out of the regeneration step.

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

For Excel types, lookup joins and wide-to-long imports see `edsl:edsl-scenario-lists`. For model selection see `ep-agent:workflow-model-selection`.
