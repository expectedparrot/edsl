---
name: expectedparrot
description: "Expected Parrot (EDSL) for research with AI and human respondents. Use whenever the user wants to design, review, run or analyze a survey, questionnaire, poll, interview or experiment; simulate respondents, personas or AI agents; label, classify, code or rate text, images or other data with LLMs; compare models or LLM judges on a task; field a survey to people (links, Prolific); or work with EDSL objects or the ep CLI. Finds the version-matched guidance for the task."
tags: [edsl, harness, routing]
---

# Expected Parrot

EDSL is the Python package behind Expected Parrot, and `ep` is its CLI. Its detailed guidance ships with the installed package, so look it up instead of working from memory:

1. Find guidance for the task: `ep skills search "<task in a few words>" --snippets`. Load a match with `ep skills show NAME --reference SKILL.md`, which prints Markdown, and run the reference commands listed at its end for specific references. Omitting `--reference` loads the whole bundle.
2. For a research method or companion package, use `ep search "<research decision>"` and follow `data.results[].next_command`.
3. Before cloud operations, check access with `ep auth status`.

Common tasks map directly to a skill:

| Task | Skill or command |
| --- | --- |
| Create or edit a questionnaire | `edsl-surveys` |
| Let the user edit a survey online | `ep edit SURVEY.ep`, then `ep pull SURVEY.ep` when they finish |
| Audit a draft questionnaire in Markdown or text | `ep surveys review-draft DRAFT` |
| Audit a saved `.ep` questionnaire and select edits | `ep surveys audit SURVEY`, then `edsl-surveys` |
| Ask a model or run a saved job | `edsl-run` |
| Import a respondent CSV | `edsl-agent-lists` |
| Share quotas, assignments or live results across survey respondents | `edsl-shared-state` |
| Build a causal experiment step by step from a hypothesis | `ep skills show edsl-simulations --reference references/causal-cli.md` |
| Measure saved simulation runs, compare mechanisms or inspect joint outcomes across seeds | `edsl-simulations` |
| Model queues, timed processes or interacting agents in a standalone experiment | `edsl-simulations` |
| Compile machines or benchmark a Rust simulation | `edsl-shared-state-rust` |
| Create a human survey link | `edsl-human-survey` |
| Email survey respondents, or get response alerts, transcripts or AI summaries | `edsl-human-survey-notifications` |
| Print a survey or collect scanned responses | `edsl-human-survey-paper` |
| Print a quiz from a Job and read scans into local Results | `edsl-paper-scans` |
| Rake respondent weights to population margins | `ep skills show edsl-results --reference SKILL.md` |
| Audit assignments, exposure or response denominators | `edsl-results-validation` |
| Pretest a survey or assess scale reliability | `edsl-survey-pretesting` |
| Summarize or export saved responses | `edsl-results` |
| Write a report, memo or article about a study | `edsl-reports` |
| Count fieldworker backups or recover their interviews | `ep surveys offline-inventory BACKUP.json`, then `edsl-offline-surveys` |

## Keep every survey in an `.ep` file

Always save a survey as an `.ep` package before you run, publish or print it, and publish from that file. If a script builds it, end the script with `survey.git.save("survey.ep")`. From then on the `.ep` file is the survey. Rerunning the script would discard later edits, so change the file instead. It keeps every version, and the user can edit it online:

1. `ep edit survey.ep` pushes it and opens the online editor. Send the user the returned `editor_url` too, and ask them to say when they are done. `--no-browser` only returns the link.
2. `ep pull survey.ep` brings their changes into the same file. Do this before any other change to it. If both copies changed, the online one wins and the local one stays only in `ep log survey.ep`.
3. Show the user what changed with `ep surveys diff survey.ep --from-ref COMMIT`, where COMMIT is the newest one `ep log survey.ep` listed before the pull.

Make your own edits to the same file with `ep surveys update-question` and related commands. When the user asks to edit a survey, offer both ways. The online editor can't open surveys with shared state, so edit those only in the file. Publishing makes a separate copy, so these edits don't reach a live survey. Publishing again (see `edsl:edsl-human-survey`) creates a new link, and responses to the old link stay separate. Tell the user before they edit a live survey.

For saved responses, generate every report from the source files with `ep results sql` or a script. Never put observed rows or computed totals into the script as literals. Pandas may not be installed, so in Python read answers with `Results.load("results.ep").select("answer.*").to_dicts()`, not `to_pandas()`.

Match the method to the requested deliverable. For a simple descriptive report, counts, a brief summary of a few responses, an export, or a question rename, go directly to the relevant command. Add qualitative coding or a model panel only when the user asks for it or the analysis requires it. A discovery suggestion does not expand the task.

To ask the person in the current conversation, use the host's question tool or chat. If the host advertises EDSL user-input cards, use `ep ask`. Never supply answers on the user's behalf. [Asking the researcher](references/research-and-project-guidance.md)

CLI output defaults to a JSON envelope with `status`, `data` or `error`, and `warnings`. Help, Markdown and raw CSV use the exit code. For a missing documented command, compare the executable, interpreter and revision in `ep info`.

Local packages work offline. Before cloud operations, `ep auth status` checks for a configured key and `ep check` tests server access. [Research packages, project files and approval history](references/research-and-project-guidance.md)

When a cloud command fails, run `ep check --timeout 10` in the same environment before suggesting a fix. A connection failure is not evidence of an invalid key. [Diagnosing cloud access](references/research-and-project-guidance.md)

## Source files

When checking sources for use as written, save packages only for inputs that pass unchanged. For a rejected input, report the exact correction and leave the package unbuilt unless the user requests a repair.

Reserve the requested filename for a complete import. If a row has too few fields, identify it and ask the source owner for the entire corrected row. Missing delimiters can shift values. Never guess which field is blank. Save useful partial work under a separate name.
