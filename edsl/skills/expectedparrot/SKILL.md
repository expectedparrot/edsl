---
name: expectedparrot
description: "Expected Parrot (EDSL) for research with AI and human respondents. Use whenever the user wants to design, review, run or analyze a survey, questionnaire, poll, interview or experiment; simulate respondents, personas or AI agents; label, classify, code or rate text, images or other data with LLMs; compare models or LLM judges on a task; field a survey to people (links, Prolific); or work with EDSL objects or the ep CLI. Finds the version-matched guidance for the task."
tags: [edsl, harness, routing]
---

# Expected Parrot

Use the EDSL Python library or `ep` CLI. Go directly to a known operation. For syntax use the command's `--help`. For an unfamiliar task or research method, use `ep search "short task description"` and follow a relevant `next_command` if useful. Use general terms because search can query hosted objects. For local guidance only, add `--kind skill --kind package`. Stay within the requested scope.

For common tasks, skip search. To read one overview, use `ep skills show NAME --reference SKILL.md`.

| Task | Skill or command |
| --- | --- |
| Create or edit a questionnaire | `edsl-surveys` |
| Audit a draft questionnaire in Markdown or text | `ep surveys review-draft DRAFT` |
| Audit a saved `.ep` questionnaire and select edits | `ep surveys audit SURVEY`, then `edsl-surveys` |
| Ask a model or run a saved job | `edsl-run` |
| Import a respondent CSV | `edsl-agent-lists` |
| Create a human survey link | `edsl-human-survey` |
| Print a survey or collect scanned responses | `edsl-human-survey-paper` |
| Print a quiz from a Job and read scans into local Results | `edsl-paper-scans` |
| Rake respondent weights to population margins | `edsl-results` |
| Audit assignments, exposure or response denominators | `edsl-results-validation` |
| Summarize or export saved responses | `edsl-results` |
| Count fieldworker backups or recover their interviews | `ep surveys offline-inventory BACKUP.json`, then `edsl-offline-surveys` |
| Organize a study or hand it off to a colleague | `edsl-study-files` |

## Leave work others can use

Honor requested paths and existing conventions. A single edit or export can stand alone. For a new multi-file study, keep saved answers in `data/`, construction in `edsl_jobs/`, analysis scripts in `analysis/` and reports in `writeup/`. Create only what helps. In a short README, give a tested command that rebuilds the export or report from saved Results. Run that command to verify it. Keep inference (`ep run`) separate.

Preserve inputs. If an import is ambiguous, request the complete corrected record and reserve the requested filename for a complete import. For a check of sources as written, report rejected inputs and leave them unbuilt. Reopen saved outputs and check their contents. Generate findings from source data and distinguish simulations from human evidence.

Confirm authorization before spending money, contacting people or publishing. For cloud access failures run `ep check --timeout 10`. See [research packages, user questions and troubleshooting](references/research-and-project-guidance.md).
