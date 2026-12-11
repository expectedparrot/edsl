# CLI usability trials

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
