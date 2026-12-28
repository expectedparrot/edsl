# CLI usability trials

## Task catalog and recurring benchmark

The [catalog](catalog.json) groups requests by the outcome a user wants. Fifteen tasks across six suites have ordinary prompts and independent artifact checks. List the task families and their frequency evidence from the repository root.

```bash
python harnesses/trials/catalog.py
python harnesses/trials/catalog.py --sources
```

Run `pytest -q tests/test_skills.py -k catalog_workflows` to check skill discovery. For each query in the catalog, the expected bundled skill must appear with a snippet among the first three search results.

Each tracked Python notebook under `docs/notebooks/` contributes at most once per task. The scan matches call names in code cells and skips cells it cannot parse. A call like `.run()` or `.select()` is a proxy for the broad workflow. Notebook counts describe example coverage. One notebook can contribute to several families.

The [public issue sample](issue-sample.tsv) takes the 30 most recently created issues through 2026-12-10 22:04:56 UTC, including closed issues and excluding PRs. Each title has one manually assigned primary goal or `other`. The QSF cluster includes multiple tickets about one migration effort. Inspect any ticket at `https://github.com/expectedparrot/edsl/issues/<issue>`. [GitHub issue selection](https://github.com/expectedparrot/edsl/issues?q=is%3Aissue+created%3A%3C%3D2026-12-10T22%3A04%3A56Z+sort%3Acreated-desc).

For actual demand, label a consecutive sample of support requests or opt-in CLI sessions, including abandoned tasks. Supply a CSV with the headings `request_id,task`, an opaque ID per independent request and one row per goal. Use `other` for unmatched goals. Repeated retries of the same goal count once. Keep the source window and denominator with the sample. The catalog accepts labels without storing prompts or account details.

```bash
python harnesses/trials/catalog.py --requests request-labels.csv
```

### Run and compare

Use a Python environment with this checkout and its `ep` entry point installed, plus the selected harness executables and provider authentication. Pi and OpenCode run with fresh configuration directories and use provider credentials from the environment. Running the benchmark uses the configured harness model accounts. The EDSL fixtures and task execution are local.

```bash
.venv/bin/python harnesses/trials/benchmark.py --harness codex claude pi opencode \
  --repeats 3 --output harnesses/trials/history/next.jsonl
python harnesses/trials/scorecard.py harnesses/trials/history/*.jsonl
```

For two runs of the same suite, use `python harnesses/trials/scorecard.py --compare BEFORE.jsonl AFTER.jsonl`. It matches harness, model, task and repetition, then reports lost and gained passes, call differences and median paired elapsed-time changes.

The default `core` suite covers seven everyday tasks. Pass `--suite fieldwork` for the two harder cases. The QSF verifier reopens the migrated survey and exercises both response paths. The Humanize case checks the local respondent page sequence through the completion message for each answer. Hosted browser submission is outside this local rehearsal. Each suite has its own task fingerprint, so the original core baseline stays comparable.

Use `--suite study` for the end-to-end message rating task. It starts with two CSVs and a test model. The scorer reopens the saved Results, verifies the message shown in each rating prompt, checks all 12 respondent–message pairs, and reconciles the CSV by pair in any row order. The notebook count for this task counts notebooks containing all four component call patterns.

Use `--suite export` for a focused trial of column selection and renaming. It starts with saved Results and checks the CSV's ordered headers, complete rows, leading zeros, punctuation and original input bytes. [Export verifier](export_handoff.py)

Use `--suite coverage` to compare predictions with shuffled human labels and to verify a batch containing complete and missing Results. The scorecard counts expected `INCOMPLETE_RUNS` receipts separately from unexpected errors. The scorer checks the saved receipt against the verification-only call. [Artifact checks](coverage_tasks.py)

Use `--suite assignment` for two fixtures where each respondent receives one assigned notice. Both shuffle the assignment rows. The second uses different key names in the two files. The verifier checks respondent identity, assigned notice, saved prompt and CSV. The scorecard records whether each harness saw `--expect-interviews` in command help and whether it passed the option to `run` or `jobs build`. [Assignment verifier](assigned_notice.py)

Select a subset with `--tasks author export`. Use `--model codex=MODEL` to select a model available to the active account. Each snapshot records the EDSL revision, suite fingerprint, model selectors, harness versions, concurrency, repeats and time limit. The runner creates a new history file for each batch, writes each finished observation immediately and refuses to overwrite a snapshot. Sessions start in separate temporary directories with matched fixtures and an instrumented CLI. The prompt leaves skill discovery up to the harness.

The primary outcome is whether the saved output satisfies the task and preserves the supplied files. Timing includes startup, model use and CLI execution. The scorecard shows successes and denominators by task and harness, CLI calls and errors, timeouts and process exits. Fieldwork failures identify the first mismatched field, route or screen. The trial history records registered CLI command names in invocation order, including help calls. New snapshots pair each failed command with its error code. The scorecard counts correct sessions with zero failed CLI calls and groups failed calls by command and code. Incomplete batches show the number missing. Compare the same tasks, prompt and scorer versions, models and concurrency when interpreting changes over time. Model aliases can move. Three repetitions of one prompt measure repeatability on that example. Add independently worded variants to measure generalization.

The [first baseline](history/README.md) includes the scored sessions and the Codex model compatibility finding. The [previous skill experiment](../../artifacts/harness-comparison-2922/skill-length/report.md) required loading a named skill. Its results remain a separate comparison.

## Instrument an individual trial

Give each fresh agent session an ordinary user request and its own directory.
Copy only required input fixtures; keep evaluator answers and previous outcomes
out of the session. Define acceptance criteria before running. Record the CLI
version, revision, authentication state (never keys), and available guidance.

Use the same logger in every session instead of asking agents to implement it:

```bash
cd /path/to/assigned-trial
python /path/to/edsl/harnesses/trials/log_ep.py <ep arguments>
```

The wrapper invokes `ep` without a shell, preserves stdout, stderr and exit code,
and saves `commands.jsonl` plus separate output files in the working directory.
It recognizes JSON envelopes and records text output (help, Markdown, CSV)
without treating it as a JSON error. Credential arguments are refused. The
logger is intended for task commands using existing authentication; do not use
it for secrets or login setup. Log only commands and observed outcomes, never
agent deliberations or full session transcripts.

Ask for a concise `session-report.md` covering artifacts, errors and workarounds,
user interventions, and any operations outside the CLI. Independently reopen
outputs and compare their contents to the task, rather than treating a success
receipt as proof of correctness. Separate offline checks, remote creation, and
browser submission. Use preview mode for a browser rehearsal if authorized;
do not add real responses or send invitations as part of a link-creation trial.

For comparisons, count CLI invocations, discovery commands (`--help`, `skills`,
`info`, `schema`), nonzero exits, and whole-session duration. Keep CLI time
separate from total session time, which includes analysis and reporting.
Before each trial, choose the command that first performs the requested work.
For CSV import, count successful `agents create` calls. For tasks with multiple
valid paths, pass each accepted prefix with its own `--task-command`.

```bash
python harnesses/trials/summarize.py trial/commands.jsonl --task-command 'agents create'
```

The summary counts calls started before the first successful matching command,
excluding help and failures as matches. Elapsed time starts at the first CLI
invocation by default. Pass `--session-start` with the harness launch timestamp
to include startup and time before the first CLI call. Missing milestones are
reported as JSON null. Check the matched operation and final artifacts against the
request before scoring success.

Document changes to prompts, fixtures, logging, and environment. A single run
per task is a diagnostic, not a reliable estimate of performance improvement.
