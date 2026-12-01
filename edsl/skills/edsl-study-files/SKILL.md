---
name: edsl-study-files
description: EDSL object source files and reproducible construction of Survey, ScenarioList, AgentList, ModelList, Jobs, and Results.
tags: [edsl, files, jobs]
---

# EDSL study files

For a previous version of a local `.ep` file, use `ep log survey.ep` to identify the commit. Use `ep inspect survey.ep --ref COMMIT --markdown` to read it, or `ep inspect survey.ep --ref COMMIT --save fielded.ep` to give a colleague an independent copy containing only that revision.

Keep object construction in readable source files, export named EDSL objects, and save durable objects with their supported `.git.save(...)` interface. Build `Jobs` from the saved component objects with `ep jobs build`; run it with `ep run ... --output results.ep`. Do not run inference as an import-time side effect of a Python source file.

Use `ep inspect agents.ep --markdown --page 1 --page-size 5` to present a page of agents with stacked traits and instructions. The same command previews saved scenarios, models, jobs, results, surveys, collections, and prompts. Check the exit code before presenting the Markdown.

For an Excel source, start with `ep inspect source.xlsx` to see sheet names, headers and typed sample rows. Use `ep scenarios create --from-xlsx` or `ep agents create --from-xlsx` with `--sheet` to import the selected worksheet directly.

For completed Results, `ep inspect pilot.ep --sample 3` returns the first three answer rows. To check what a model actually saw, follow `commands.inspect_recorded_prompts` in the JSON summary. Compare the saved user prompt with the answer from the same interview. A missing recorded prompt leaves that comparison unknown.

For a model replication table, use `ep inspect models.ep --sample 4` to inspect the saved generation settings. Export every entry in its original order with `ep models export models.ep --column model_name --column service_name --column temperature --output lineup.csv`. Repeated model names can represent different settings. An empty parameter cell can mean absent or null.

Common files include `study_survey.py`, `study_scenario_list.py`, `study_agent_list.py`, and optionally `study_model_list.py`. Use `ep models create` for ordinary model selections when it covers the needed configuration.

Use the installed CLI help and `edsl:edsl-surveys` for current APIs. A scenario field must be consumed by the survey where required by the installed EDSL validation rules. `Agent.name` is a distinct constructor field, not a trait.

To audit whether saved Results cover the intended sample, compare them directly with the original Jobs package: `ep results check-assignments results.ep --against study.ep -n 2` for a two-wave study. The error details identify a missing wave even when a duplicate keeps the total row count correct.

This skill covers EDSL file and object conventions only. Study design choices, cost approval, remote execution policies, reporting workflows, and EP Agent scaffolds belong to the separately managed EP Agent environment (`ep-agent:workflow-file-layout`, `ep-agent:workflow-model-selection`).

For a partner feed of selected Results, use `ep results export results.ep --filter "answer.share == 'Yes'" --field answer.follow_up requests --output referrals.ndjson`. Repeat `--field COLUMN NAME` for each field the recipient should receive. The JSON Lines export preserves arrays, nulls, and source order and returns the written row count.

To enrich one saved ScenarioList from another, use `ep scenarios join visits.ep rates.ep --on site --on period --id-field visit_id --output priced.ep`. When choosing between lookup tables, run the join on each candidate with `--check-only --require-value FIELD --id-field ID`. This reports each affected input record, including repeated keys. Read the unmatched and incomplete counts and their examples. If examples are truncated and you need every ID, increase `--max-examples`. Use the same required fields when saving the chosen join.

Check a local CSV with `ep inspect input.csv` to see its header, row count and a sample. CSV list imports report the first malformed record and its source lines before saving. A short record cannot identify which column was omitted. If the study needs every source row, request the complete record before handing off the list.

When a run reports failed interviews, inspect `data.meta.completion.answered_interviews` and `data.meta.failed_interview_count` in the run receipt. A row with a saved answer can also have a failed question. Use the saved Results when reporting which answers are available.
