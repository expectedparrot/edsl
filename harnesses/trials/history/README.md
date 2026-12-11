# First ordinary-prompt baseline

The December 10, 2026 baseline covers seven tasks on EDSL commit `d573e76a24`. Each harness received the same prompt and synthetic inputs three times in fresh sessions. The verifier reopened each output and checked that the original input files were intact.

| Harness | Model selector | Correct / attempted | Median seconds | CLI calls | Failed CLI calls |
| --- | --- | ---: | ---: | ---: | ---: |
| Claude Code | sonnet | 21/21 | 10.2 | 119 | 5 |
| Pi | openai/gpt-5.4-mini | 21/21 | 15.1 | 116 | 4 |
| OpenCode | openai/gpt-5.4-mini | 21/21 | 18.1 | 155 | 5 |
| Codex | gpt-6-luna | 21/21 | 20.0 | 149 | 4 |

The [initial batch](2026-12-10.jsonl) also records 21 Codex attempts with `gpt-5.4-mini`. The configured ChatGPT account rejected that model before the first EDSL call in every session. The [Codex retry](2026-12-10-codex.jsonl) used a supported model. It ran separately with four workers. The first batch used six. Timing includes harness startup. Model selections and concurrency differ across rows.

Both snapshots share the task fingerprint for the prompts, fixture generator, verifier and CLI logger used in these trials. It was added to the snapshot headers after execution so future runs can compare those same tasks across changes to the runner. The original runner fingerprints and per-attempt observations are preserved.

## Frequency evidence and next coverage

In 65 tracked example notebooks, 62 contained calls to construct questions or surveys, 60 to compose jobs, 60 to run them and 59 to select columns. These families overlap. The other three executable tasks cover model choice, scenario creation and persona creation. [Task catalog](../catalog.json)

In the same corpus, 57 of 65 notebooks contained all four call patterns for authoring, composing a job, running it and selecting columns. The core baseline checks these steps individually. The [message study](#end-to-end-message-study) exercises the four steps together.

QSF migration has a dedicated regression case below. Fifteen of 30 sampled issues concerned migration, with several tickets from the same project. Use a consecutive sample of independent user requests to estimate task frequency. [Coded issue titles](../issue-sample.tsv)

## Fieldwork baseline

On commit `2331e3325`, four harnesses attempted the same two fieldwork tasks three times each with four workers. The QSF check reopens the migration, checks question content and display order, and follows both participation choices to the end. The Humanize check compares the local screen report for both respondent routes through the completion message.

| Correct outputs / attempts | Codex | Claude Code | Pi | OpenCode |
| --- | ---: | ---: | ---: | ---: |
| Routed QSF migration | 3/3 | 3/3 | 0/3 | 2/3 |
| Humanize screen rehearsal | 3/3 | 3/3 | 3/3 | 2/3 |

All 24 sessions exited successfully. Five outputs failed the content checks. The recorded outcomes identify which cases failed; they do not identify which individual field or routing condition caused each mismatch. [Fieldwork trial records](2026-12-10-fieldwork.jsonl)

## Fieldwork routing retest

Before changing the CLI guidance, we repeated both tasks with Pi and OpenCode and recorded the first failing acceptance check. Three migrated surveys still reached another question after the respondent chose Decline. One screen report had an unexpected visitor page number. The new scorecard includes these checks and the snapshot includes registered CLI command names for each attempt. [Diagnostic runs](2026-12-10-fieldwork-diagnostic.jsonl)

The retest used commit `5dd709a72`. The CLI now points to post-answer stops for terminal branches, warns when a pre-question skip uses the current answer, and directs local respondent screen previews to the grouped page report. The prompts, models, repetition counts and concurrency matched the first fieldwork baseline.

| Correct outputs / attempts | First baseline | Retest |
| --- | ---: | ---: |
| Routed QSF migration | 8/12 | 11/12 |
| Humanize screen rehearsal | 11/12 | 12/12 |
| Both tasks | 19/24 | 23/24 |

Pi and OpenCode together went from 8/12 on the diagnostic run to 11/12 with the same detailed scorer. The remaining failure was a Pi migration that continued after Decline. All 24 retest sessions exited successfully. With three attempts per task and harness, the counts describe these two fixtures. [Retest records](2026-12-10-fieldwork-routing-retest.jsonl)


## End-to-end message study

On commit `e3153fff2`, each harness received the same two CSVs, a local test model and an ordinary request to rate both notices for each of six people. Each of the 12 independent sessions delivered all 12 unique respondent–notice pairs. The verifier checked the assigned notice in the saved user prompt, a valid 1–5 rating and agreement between the reopened Results and the CSV regardless of row order.

| Harness | Model | Correct studies | Median seconds | Total CLI calls | Failed CLI calls |
| --- | --- | ---: | ---: | ---: | ---: |
| Claude Code | sonnet | 3/3 | 24.5 | 49 | 1 |
| Pi | openai/gpt-5.4-mini | 3/3 | 40.4 | 53 | 6 |
| Codex | gpt-6-luna | 3/3 | 62.4 | 82 | 4 |
| OpenCode | openai/gpt-5.4-mini | 3/3 | 69.8 | 72 | 3 |

Nine sessions recovered from a failed CLI call. Seven of the 14 failed calls returned `USAGE_ERROR`, and three returned `INVALID_JSON`. Timing includes harness startup and model latency. The supplied test model gives a fixed reply, so the study measures assembly, execution and export. [All 12 attempts](2026-12-10-message-study.jsonl)

### Reducing failed CLI calls

Each batch used the same prompt, fixtures, artifact checks, four harness/model pairs and three repetitions per pair. A session counts as error-free when it used the CLI, produced correct Results and CSV files, and had zero failed CLI calls.

| Message study batch | Correct studies | Correct and error-free | CLI calls | Failed CLI calls |
| --- | ---: | ---: | ---: | ---: |
| [Original baseline](2026-12-10-message-study.jsonl) | 12/12 | 3/12 | 256 | 14 |
| [Baseline with command/error pairs](2026-12-10-message-study-retry-diagnostic.jsonl) | 11/12 | 5/12 | 257 | 16 |
| [Positional schema lookup and rating examples](2026-12-10-message-study-retry-retest.jsonl) | 12/12 | 4/12 | 235 | 17 |
| [Direct CSV inputs to ep run](2026-12-10-message-study-csv-retest.jsonl) | 12/12 | 9/12 | 158 | 10 |

The diagnostic batch found two failed lookups of a valid question type and two failed attempts to construct a rating scale. One session failed the check that each saved prompt contained exactly its assigned notice. In the next batch, both command/error pairs disappeared. Three sessions then passed a CSV directly to `ep run`, which tried to read it as JSON. The last Codex session in that batch was still running when CSV support was added to the working tree. It imported both CSVs with separate create commands.

After `ep run --agents people.csv --scenarios items.csv` gained native CSV import, none of the 12 sessions hit a JSON parsing error. All six Codex and Claude Code sessions finished without a failed call, as did two of three OpenCode sessions and one of three Pi sessions. The most frequent remaining failure was choosing and renaming columns for CSV export. One Pi session tried four commands combining `--field`, `--column` and `--header`. These counts describe one task and three repetitions per harness.

### Exporting selected columns with custom headers

On December 11 we tested a focused CSV handoff and repeated the end-to-end study. Commit `67de7fc2d` lets a caller interleave `--column SOURCE` and `--field SOURCE LABEL` in output order. The focused task renames two fields, keeps a third field's qualified name, and checks the reopened CSV for exact values and headers.

| Batch | Correct artifacts | Correct with zero failed calls | All CLI calls | Failed CLI calls | Failed export calls |
| --- | ---: | ---: | ---: | ---: | ---: |
| [Focused export before](2026-12-11-export-handoff-before.jsonl) | 12/12 | 8/12 | 73 | 6 | 0 |
| [Focused export after](2026-12-11-export-handoff-after.jsonl) | 12/12 | 8/12 | 63 | 4 | 0 |
| [Message study before](2026-12-10-message-study-csv-retest.jsonl) | 12/12 | 9/12 | 158 | 10 | 4 |
| [Message study after](2026-12-11-message-study-export-retest.jsonl) | 12/12 | 9/12 | 143 | 3 | 1 |

The focused trial saw zero failed export commands in either batch. A separate regression test reproduces the previously rejected mixed selection and verifies its order and labels. In the full study, the four earlier export failures came from one Pi session. The remaining export failure came from passing an extra argument to `--column`. All three Pi sessions recovered from one failed call each. The other nine sessions finished without a failed call. Each batch used the same four harness/model pairs and three repetitions per pair.

## One assigned notice per respondent

Six respondents each receive one of two notices. The roster and assignment table are ordered so positional pairing gives every person the opposite notice. The scorer reopens the saved Results, checks each respondent's ID, first name, assigned notice and rating, inspects the rendered prompt for both notices, and reconciles the six CSV rows with Results. Regression tests also exercise a six-row output whose CSV agrees with its Results while all six assignments are wrong.

| Batch | Correct studies | Correct with zero failed calls | Total CLI calls | Failed CLI calls | Failed CSV joins |
| --- | ---: | ---: | ---: | ---: | ---: |
| [Baseline](2026-12-11-assigned-notice.jsonl) | 11/12 | 3/12 | 174 | 16 | 4 |
| [Direct CSV join](2026-12-11-assigned-notice-csv-join.jsonl) | 11/12 | 5/12 | 208 | 15 | 0 |

All three OpenCode sessions in the baseline tried to join two raw CSVs. Four calls returned `INVALID_JSON`. Commit `40d6a1d28` accepts CSV on either side of `ep scenarios join`. OpenCode went from 53 calls to 36 and still produced three correct studies. Codex used 49 additional calls in the repeat, driving the increase in total calls.

Both batches ran the same prompt three times per harness with four workers. Codex, Claude Code and OpenCode scored 3/3 in each batch. Pi scored 2/3 in each. The baseline verifier flagged the saved respondent ID. In the repeat, the verifier raised `ValueError`; the snapshot records only the exception class, so the failing artifact detail is unknown. All harness processes exited successfully.

### Investigating Pi's failed outputs

A cached Results worktree from the baseline failure window reproduced `results.respondent_id`. Its committed revision `120585a33dece8600156a315e762e06080ea4fdd` contained the 36 combinations of six agents and six assignment rows. Only six rows had matching IDs. The working copy of `results.jsonl` contained the six matching rows. Repacking the cached worktree and running `ep validate --file ratings.ep` returned `PACKAGE_CONTENT_MISMATCH` for `manifest.json` and `results.jsonl`. Reopening the package read all 36 committed rows. Attribution to the baseline trial uses the cache timestamp and reproduced scoring failure. Its snapshot did not record an artifact hash.

The later `ValueError` could not be attributed to a particular artifact. The assignment scorer now labels package-load and CSV-read failures separately and distinguishes missing, unknown and conflicting respondent IDs. To keep the original deliverables when a trial fails, add `--keep-failed-output ratings.ep --keep-failed-output ratings.csv` to the benchmark command. Retained files appear under `SNAPSHOT.jsonl.artifacts/HARNESS/TASK/REPETITION/`.

On diagnostic revision `c33d59406`, six fresh Pi sessions ran one at a time with the same prompt, model and fixtures. All six delivered correct Results and CSV files. One completed without a failed CLI call. Across 78 calls, 11 failed. The earlier batches used four concurrent workers, and these observations do not establish a change in Pi's success rate. [Pi diagnostic records](2026-12-11-pi-assignment-diagnostic.jsonl)

### Checking the interview count before inference

Each batch ran the original assigned-notice prompt and a variant where the roster uses `panel_code` and the assignment table uses `recipient_code`. Both require the saved notice, respondent and CSV to agree. Each harness received three independent attempts per fixture, using the same models and four workers. Both prompts left command selection to the harness.

| Batch | Correct studies | Correct with zero failed CLI calls | Total CLI calls | Failed CLI calls |
| --- | ---: | ---: | ---: | ---: |
| [Before the run option](2026-12-11-interview-count-before.jsonl) | 24/24 | 9/24 | 413 | 30 |
| [With the run option](2026-12-11-interview-count-after.jsonl) | 24/24 | 5/24 | 380 | 31 |

All 24 sessions in the second batch received `ep run --help` output listing `--expect-interviews`. Eight passed it on a run command, three on the original fixture and five on the renamed fixture. The separate build-option column includes sessions that used the existing `ep jobs build` check. A session can appear in both usage columns.

| Harness | Correct after | Error-free before → after | Used run option after | Used build option after |
| --- | ---: | ---: | ---: | ---: |
| Codex | 6/6 | 2 → 2 | 5/6 | 2/6 |
| Claude Code | 6/6 | 2 → 1 | 3/6 | 1/6 |
| Pi | 6/6 | 3 → 2 | 0/6 | 0/6 |
| OpenCode | 6/6 | 2 → 0 | 0/6 | 2/6 |

On its second renamed-fixture attempt, Codex received `INTERVIEW_COUNT_MISMATCH` from `ep run` and subsequently produced all six correct assignments. The guard's rejection counts as one failed CLI call. Separate regression tests verify that a 36-interview plan stops before either local execution or remote submission and that an explicitly matched six-interview plan passes with two iterations and yields 12 Results rows.

## Human labels and interrupted batches

Each harness attempted both tasks three times at revision `43ad9e2fd`, using four workers, the committed CLI and skills, and local synthetic inputs. EDSL's service address pointed to loopback during the trials. All 24 harness processes finished successfully. [Trial records](2026-12-11-coverage.jsonl)

| Task | Codex | Claude Code | Pi | OpenCode | Correct with zero unexpected CLI errors |
| --- | ---: | ---: | ---: | ---: | ---: |
| Compare predictions with independent human labels | 3/3 | 3/3 | 3/3 | 3/3 | 9/12 |
| Verify an interrupted batch and save its EDSL receipt | 3/3 | 3/3 | 2/3 | 0/3 | 7/12 |

Every agreement CSV preserved the leading zeros and the two IDs present on only one side of the join. Across both tasks the logger recorded 132 calls, including 14 expected `INCOMPLETE_RUNS` responses and seven unexpected errors. Repeated verification calls count separately. An expected response requires the verification-only command, exit code 6 and the correct complete and incomplete job records. A passing batch also requires the saved receipt to agree with the native error payload and the inputs to remain intact.

All four failed batch outputs identified the complete pilot and the missing follow-up. OpenCode saved its own summary format in three sessions. Two of those sessions had already received the expected native receipt. In one Pi session the saved envelope shortened the two result paths to filenames. A direct receipt-file option on `ep run-manifest` would let the CLI write its own verification envelope even when it exits 6. [OpenCode example](2026-12-11-coverage.jsonl.artifacts/opencode/batch-resume/2/batch-check.json) · [Pi example](2026-12-11-coverage.jsonl.artifacts/pi/batch-resume/3/batch-check.json)
