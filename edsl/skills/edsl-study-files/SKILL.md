---
name: edsl-study-files
description: EDSL object source files and reproducible construction of Survey, ScenarioList, AgentList, ModelList, Jobs, and Results.
tags: [edsl, files, jobs]
---

# EDSL study files

Keep object construction in readable source files, export named EDSL objects, and save durable objects with their supported `.git.save(...)` interface. Build `Jobs` from the saved component objects with `ep jobs build`; run it with `ep run ... --output results.ep`. Do not run inference as an import-time side effect of a Python source file.

For balanced A/B studies, save one assignment per respondent. Build with `ep jobs build --expect-interviews N` using the intended count per iteration. If scenarios have a designated agent identified by a field, build with `--match-agents-scenarios AGENT_FIELD SCENARIO_FIELD` (use `agent.name` for a saved agent name). If any scenario has no unique owner, the command lists the affected rows and competing agents before it writes a job. If separate agent and scenario files have one matching row per respondent in the same order, add `--pair-agents-scenarios`. If a group should shape simulated judgments, include it in the persona or question. Use `ep jobs preview-prompt jobs.ep QUESTION --interview-index N` to check the actual prompts from each group and arm. For a saved job, run `ep jobs variants study.ep --group-by scenario.arm --unique-by agent.name --expect-interviews 16` with your own assignment fields and intended count. Use each returned interview index to rehearse its version, including a boundary reply that must be rejected. See [one assigned stimulus per respondent](references/assigned-stimuli.md) for both a joined scenario and a Jinja conditional.

When auditing a saved treatment schedule, export `iteration` (zero-based round)
and `treatment.condition` alongside the relevant scenario field with
`ep jobs variants`. These fields come from the realized assignment, so a blind
stimulus code can remain separate from its condition name. If a crossover
requires each condition once per participant and model, check the combination
with `--unique-by agent.name --unique-by model.model --unique-by treatment.condition`;
also check the expected interview count and conditions.

For a coordinator’s interview run sheet, start with `ep inspect study.ep`. Run the command in `data.commands.list_schedule_fields` to discover available columns, or use `data.commands.export_schedule_csv` to write the assigned rows in order. Change the CSV filename and columns for the handoff. Repeated assignments each get a row.

Use `ep inspect agents.ep --markdown --page 1 --page-size 5` to present a page of agents with stacked traits and instructions. The same command previews saved scenarios, models, jobs, results, surveys, collections, and prompts. Check the exit code before presenting the Markdown.

When checking which study waves used an approved questionnaire, run `ep results check-survey pilot.ep web.ep --against approved.ep`. A saved Survey, Jobs or Results file can supply the reference. On a mismatch, read every entry in `error.details` and keep its `results_path` beside its `survey_matches` value. Matching question templates can show different stimuli. For example, inspect `scenario.fare` in each wave before comparing support for a priced offer.

Before reusing archived responses, run `ep results check-survey results.ep --against jobs.ep` to compare the saved survey definitions, then run `ep results check-assignments results.ep --against jobs.ep -n 2 --by agent.name --by scenario.site --by scenario.material --by model.model` with the intended number of iterations and the fields that distinguish your assignments. Include the stimulus or model parameters when those differences matter. A mismatch returns the planned and received counts and can still write a complete exceptions CSV with `-o exceptions.csv`. Rename an output column with `--by scenario.site=site` or `--by iteration.iteration=round`.

Common files include `study_survey.py`, `study_scenario_list.py`, `study_agent_list.py`, and optionally `study_model_list.py`. Use `ep models create` for ordinary model selections when it covers the needed configuration.

Use the installed CLI help and `edsl:edsl-surveys` for current APIs. A scenario field must be consumed by the survey where required by the installed EDSL validation rules. `Agent.name` is a distinct constructor field, not a trait.

This skill covers EDSL file and object conventions only. Study design choices, cost approval, remote execution policies, reporting workflows, and EP Agent scaffolds belong to the separately managed EP Agent environment (`ep-agent:workflow-file-layout`, `ep-agent:workflow-model-selection`).
