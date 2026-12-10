---
name: edsl-run
description: Ask an AI model a question or run a prepared EDSL survey or Jobs package, save results, and retrieve the completed answers.
tags: [edsl, execution]
---

# Run a question or saved job

For a single question, discover an available model with
`ep models --text --sort input-price --limit 5`. Read the returned service,
pricing, and model ID; select one that fits the task and budget. No ModelList
or Jobs construction is needed for a one-off question. Check cloud access
with `ep auth status` and `ep check` before a remote run; never print keys.

```bash
ep run --question "Explain the requested topic in one sentence." --model MODEL_ID --output results.ep
ep validate --file results.ep
ep results select --file results.ep --column 'answer.*' --column model.model --limit 5
```

Replace MODEL_ID with the catalog value. Blocking runs require `--output`;
stdout is a small receipt, not completed answers. Inspect `status` and warnings,
then reopen the saved Results and report the actual answer. Results validation
checks deserialization, not whether answers are complete or correct. Do not
substitute a test model when the user requested a real model. A test model is
appropriate for an explicitly offline smoke test.

For a prepared job, validate and run it directly:

```bash
ep validate --file jobs.ep
ep run jobs.ep --output results.ep
```

Use `ep run --help` when combining components or changing run options. Component
overrides replace that part of the base job. `--local` runs EDSL here but hosted
models still call their providers. For larger jobs, use `ep jobs cost jobs.ep`
and check the interview count and budget before execution.

For long remote work, `ep run jobs.ep --background` returns a job UUID and
follow-up commands. Check `ep jobs status UUID` and retrieve completed output
with `ep jobs results UUID --output results.ep`. Background mode cannot save
completed output immediately; combine `--background --wait --output results.ep`
only when you intend to wait. On failure, inspect the returned diagnostic and
job status before resubmitting paid work.

For summaries and exports, load `ep skills show edsl-results --reference SKILL.md`.
