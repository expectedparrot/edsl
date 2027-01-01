---
name: expectedparrot
description: "Expected Parrot (EDSL). Use whenever asked to draft, review, take or field a survey or questionnaire, design an experiment with simulated respondents, or plan or run LLM tasks to label, classify or rate data or compare models. Includes Markdown drafts, skip logic and agreement between raters. Use for .ep files and the ep CLI. Skip routine CSV cleanup and summaries of existing responses unless the user is working with EDSL."
metadata:
  tags: [edsl, harness, routing]
---

# Expected Parrot

Honor the requested tools and format. A questionnaire draft can stay in Markdown. Use the EDSL Python library or `ep` CLI for EDSL work. Go directly to a known operation. For syntax use the command's `--help`. For an unfamiliar task or research method, use `ep search "short task description"` and follow a relevant `next_command` if useful. Use general terms because search can query hosted objects. For local guidance only, add `--kind skill --kind package`. Stay within the requested scope.

For common tasks, skip search. To read one overview, use `ep skills show NAME --reference SKILL.md`.

| Task | Skill or command |
| --- | --- |
| Create or edit a questionnaire | `edsl-surveys` |
| Answer a local survey yourself or resume assigned interviews | `edsl-surveys` for `ep surveys take` or `ep jobs take` |
| Let the user edit a survey online | `ep edit SURVEY.ep`, then `ep pull SURVEY.ep` when they finish |
| Audit a draft questionnaire in Markdown or text | `ep surveys review-draft DRAFT` |
| Audit a saved `.ep` questionnaire and select edits | `ep surveys audit SURVEY`, then `edsl-surveys` |
| Ask a model or run a saved job | `edsl-run` |
| Simulate respondents with different traits | `edsl-agent-lists` |
| Have LLMs classify or rate many items | `edsl-judgment-evaluations` |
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
| Grade recorded answers with a key or rubric | `edsl-results-scoring` |
| Compare predictions to references or measure rater agreement | `edsl-results-classification` |
| Rake respondent weights to population margins or check a weighted mean | `edsl-results-weighting` |
| Audit assignments, exposure or response denominators | `edsl-results-validation` |
| Pretest a survey or assess scale reliability | `edsl-survey-pretesting` |
| Summarize or export saved responses | `edsl-results` |
| Query nested answers, export SQLite or DuckDB, or compare surveys in one database | `edsl-results-database` |
| Trace recorded inference costs, token usage and failures by model and question | `edsl-results-inference` |
| Write a report, memo or article about a study | `edsl-reports` |
| Count fieldworker backups or recover their interviews | `ep surveys offline-inventory BACKUP.json`, then `edsl-offline-surveys` |
| Organize a study or hand it off to a colleague | `edsl-study-files` |

## Keep every survey in an `.ep` file

Always save a survey as an `.ep` package before you run, publish or print it, and publish from that file. If a script builds it, end the script with `survey.git.save("survey.ep")`. From then on the `.ep` file is the survey. Rerunning the script would discard later edits, so change the file instead. It keeps every version, and the user can edit it online:

1. `ep edit survey.ep` pushes it and opens the online editor. Send the user the returned `editor_url` too, and ask them to say when they are done. `--no-browser` only returns the link.
2. `ep pull survey.ep` brings their changes into the same file. Do this before any other change to it. If both copies changed, the online one wins and the local one stays only in `ep log survey.ep`.
3. Show the user what changed with `ep surveys diff survey.ep --from-ref COMMIT`, where COMMIT is the newest one `ep log survey.ep` listed before the pull.

Make your own edits to the same file with `ep surveys update-question` and related commands. When the user asks to edit a survey, offer both ways. The online editor can't open surveys with shared state, so edit those only in the file. Publishing makes a separate copy, so these edits don't reach a live survey. Publishing again (see `edsl:edsl-human-survey`) creates a new link, and responses to the old link stay separate. Tell the user before they edit a live survey.

For saved responses, generate every report from the source files with `ep results sql` or a script. Never put observed rows or computed totals into the script as literals. Pandas may not be installed, so in Python read answers with `Results.load("results.ep").select("answer.*").to_dicts()`, not `to_pandas()`.

## Leave work others can use

Honor requested paths and existing conventions. A single edit or export can stand alone. For a new multi-file study, keep saved answers in `data/`, construction in `edsl_jobs/`, analysis scripts in `analysis/` and reports in `writeup/`. Create only what helps. In a short README, give a tested command that rebuilds the export or report from saved Results. Run that command to verify it. Keep inference (`ep run`) separate.

Preserve inputs. If an import is ambiguous, request the complete corrected record and reserve the requested filename for a complete import. For a check of sources as written, report rejected inputs and leave them unbuilt. Reopen saved outputs and check their contents. Generate findings from source data and distinguish simulations from human evidence.

Confirm authorization before spending money, contacting people or publishing. For cloud access failures run `ep check --timeout 10`. See [research packages, user questions and troubleshooting](references/research-and-project-guidance.md).
