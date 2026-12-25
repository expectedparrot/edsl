---
name: expectedparrot
description: "Expected Parrot (EDSL). Use whenever asked to draft, review or field a survey or questionnaire, design an experiment with simulated respondents, or plan or run LLM tasks to label, classify or rate data or compare models. Includes Markdown drafts, skip logic and agreement between raters. Use for .ep files and the ep CLI. Skip routine CSV cleanup and summaries of existing responses unless the user is working with EDSL."
metadata:
  tags: [edsl, harness, routing]
---

# Expected Parrot

Honor the requested tools and format. A questionnaire draft can stay in Markdown. Use the EDSL Python library or `ep` CLI for EDSL work. Go directly to a known operation. For syntax use the command's `--help`. For an unfamiliar task or research method, use `ep search "short task description"` and follow a relevant `next_command` if useful. Use general terms because search can query hosted objects. For local guidance only, add `--kind skill --kind package`. Stay within the requested scope.

For common tasks, skip search. To read one overview, use `ep skills show NAME --reference SKILL.md`.

| Task | Skill or command |
| --- | --- |
| Create or edit a questionnaire | `edsl-surveys` |
| Audit a draft questionnaire in Markdown or text | `ep surveys review-draft DRAFT` |
| Audit a saved `.ep` questionnaire and select edits | `ep surveys audit SURVEY`, then `edsl-surveys` |
| Ask a model or run a saved job | `edsl-run` |
| Simulate respondents with different traits | `edsl-agent-lists` |
| Have LLMs classify or rate many items | `edsl-judgment-evaluations` |
| Import a respondent CSV | `edsl-agent-lists` |
| Create a human survey link | `edsl-human-survey` |
| Email survey respondents, or get response alerts, transcripts or AI summaries | `edsl-human-survey-notifications` |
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
