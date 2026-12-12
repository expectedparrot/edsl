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
| Ask a model or run a saved job | `edsl-run` |
| Import a respondent CSV | `edsl-agent-lists` |
| Create a human survey link | `edsl-human-survey` |
| Rake respondent weights to population margins | `ep skills show edsl-results --reference SKILL.md` |
| Audit assignments, exposure or response denominators | `edsl-results-validation` |
| Summarize or export saved responses | `edsl-results` |

For saved responses, generate every report from the source files with `ep results sql` or a script. Never put observed rows or computed totals into the script as literals.

For other operations use `ep skills search "<task topic>" --snippets`. Follow `reference_commands` for a specific reference. Omitting `--reference` loads the whole bundle. For research methods and companion packages, use `ep search "<research decision>"` and follow `data.results[].next_command`.

CLI output defaults to a JSON envelope with `status`, `data` or `error`, and `warnings`. Help, Markdown and raw CSV use the exit code. For a missing documented command, compare the executable, interpreter and revision in `ep info`.

Local packages work offline. Before cloud operations, `ep auth status` checks for a configured key and `ep check` tests server access. [Research packages, project files and approval history](references/research-and-project-guidance.md)
