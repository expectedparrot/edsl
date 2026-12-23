---
name: edsl-harness
description: Orientation for EDSL and Expected Parrot tasks, including surveys, simulated respondents, and response analysis. Find version-matched skills, research playbooks, and package guidance, and check cloud access.
tags: [edsl, harness, routing]
---

# Choose EDSL guidance

When checking sources for use as written, save packages only for inputs that pass unchanged. For a rejected input, report the exact correction and leave the package unbuilt unless the user requests a repair.

Reserve the requested filename for a complete import. If a row has too few fields, identify it and ask the source owner for the entire corrected row. Missing delimiters can shift values. Never guess which field is blank. Save useful partial work under a separate name.

Run `ep skills show NAME --reference SKILL.md` for the matching task.

| Task | Skill or command |
| --- | --- |
| Create or edit a questionnaire | `edsl-surveys` |
| Audit a draft questionnaire in Markdown or text | `ep surveys review-draft DRAFT` |
| Audit a saved `.ep` questionnaire and select edits | `ep surveys audit SURVEY`, then `edsl-surveys` |
| Ask a model or run a saved job | `edsl-run` |
| Import a respondent CSV | `edsl-agent-lists` |
| Create a human survey link | `edsl-human-survey` |
| Email survey respondents, or get response alerts, transcripts or AI summaries | `edsl-human-survey-notifications` |
| Print a survey or collect scanned responses | `edsl-human-survey-paper` |
| Print a quiz from a Job and read scans into local Results | `edsl-paper-scans` |
| Grade recorded answers with a key or rubric | `edsl-results-scoring` |
| Compare predictions to references or measure rater agreement | `edsl-results-classification` |
| Rake respondent weights to population margins or check a weighted mean | `edsl-results-weighting` |
| Audit assignments, exposure or response denominators | `edsl-results-validation` |
| Summarize or export saved responses | `edsl-results` |
| Count fieldworker backups or recover their interviews | `ep surveys offline-inventory BACKUP.json`, then `edsl-offline-surveys` |

For saved responses, generate every report from the source files with `ep results sql` or a script. Never put observed rows or computed totals into the script as literals.

Match the method to the requested deliverable. For a simple descriptive report, counts, a brief summary of a few responses, an export, or a question rename, go directly to the relevant command. Add qualitative coding or a model panel only when the user asks for it or the analysis requires it. A discovery suggestion does not expand the task.

To ask the person in the current conversation, use the host's question tool or chat. If the host advertises EDSL user-input cards, use `ep ask`. Never supply answers on the user's behalf. [Asking the researcher](references/research-and-project-guidance.md)

For other operations use `ep skills search "<task topic>" --snippets`. Follow `reference_commands` for a specific reference. Omitting `--reference` loads the whole bundle. For research methods and companion packages, use `ep search "<research decision>"` and follow `data.results[].next_command`.

CLI output defaults to a JSON envelope with `status`, `data` or `error`, and `warnings`. Help, Markdown and raw CSV use the exit code. For a missing documented command, compare the executable, interpreter and revision in `ep info`.

Local packages work offline. Before cloud operations, `ep auth status` checks for a configured key and `ep check` tests server access. [Research packages, project files and approval history](references/research-and-project-guidance.md)

When a cloud command fails, run `ep check --timeout 10` in the same environment before suggesting a fix. A connection failure is not evidence of an invalid key. [Diagnosing cloud access](references/research-and-project-guidance.md)
