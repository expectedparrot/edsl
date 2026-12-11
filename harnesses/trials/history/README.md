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

In a separate sample of 30 public issues, 15 had Qualtrics migration as their primary topic, and four focused on human survey delivery. Several migration issues describe the same project. The next coverage priorities are a small QSF import with a routed follow-up and a respondent-facing preview with a verifiable completion path. A consecutive sample of real user requests would show how often these and other goals occur in practice. [Coded issue titles](../issue-sample.tsv)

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
