---
name: edsl-run
description: Ask an AI model a question, run an EDSL survey or Jobs package, retrieve answers, or resume a batch of saved jobs with missing results.
tags: [edsl, execution]
---

# Run a question or saved job

For every remote run, pass `--results_description` with a meaningful name for the Results object. Use the study title and include the wave, model or variant when it distinguishes runs. In Python use `job.run(results_description="Transit survey — pilot")`. `--remote_inference_description` labels the queued job and `--output` sets the local filename.

```bash
ep run --question "What is the capital of France?" --model MODEL_ID --results_description "Geography check — MODEL_ID" --output results.ep
ep results select --file results.ep --column 'answer.*' --column model.model
```

For a manuscript and figures in a local FileTree package, use `--file-tree paper.ep` and include `{{ scenario.file_tree }}` in the question. The entire committed snapshot becomes one scenario. Check that all files may be shared. See `edsl:edsl-file-trees` for local preview before submitting.

If choosing a model, `ep models --text --sort input-price --limit 5` returns IDs, services and prices. Check cloud access with `ep auth status` and `ep check`. Foreground runs wait and require `--output`. The JSON receipt identifies the saved Results. Read answers from that file.

```bash
ep validate --file jobs.ep
ep run jobs.ep --results_description "Transit survey — pilot" --output results.ep
```

Component flags replace the matching part of a saved job. For a known study size, add `--expect-interviews N` to check the final plan per iteration before inference. `--local` selects the local runner. Hosted models still call their providers. Estimate a large run with `ep jobs cost jobs.ep`.

Use `ep run jobs.ep --local --output results.ep` for shared state, option sampling, randomized scale direction or whole-block randomization. Full remote job execution refuses these designs. See `edsl:edsl-shared-state` for rehearsing shared-state interviews locally and deploying a survey to people.

`ep run jobs.ep --background --results_description "Transit survey — wave 2"` returns a UUID. Use `ep jobs status UUID` and `ep jobs results UUID --output results.ep`, or add `--wait --output results.ep` at submission. Check the existing job before resubmitting after a failure.

## Share the progress link and check for failures

A remote run has a progress page. Python and foreground `ep run` print `Job progress: URL` to stderr when the job starts. The `--background` receipt gives it as `progress_bar_url`. If a run may take more than about 30 seconds, start it in the background and give the user the link straight away, so they can watch it. The page is private to their account.

A finished run can still have failed answers, which are usually blank. Python prints a `WARNING` listing how many failed, for which models and why. `ep run` lists them under `PARTIAL_RESULTS`. `ep results outcomes results.ep` checks a saved file. Tell the user about failures, and exclude or rerun those answers before scoring or summarizing: a blank is not a wrong answer. `ep jobs errors UUID` shows the job's full error report.

## Resume a batch of saved jobs

To check a batch for incomplete jobs, use `ep run-manifest batch.json`. Give each run a distinct `results_description` before adding `--execute` to run only jobs with missing or incomplete results.

```json
{"runs":[{"job_path":"jobs/pilot.ep","result_path":"results/pilot.ep","prediction_count":12,"results_description":"Transit survey — pilot"}]}
```

Run from the project directory. Relative job paths use the working directory. Relative result paths use the working directory or `--result-base`. Verification compares saved Results row counts with the expected counts. An `INCOMPLETE_RUNS` receipt lists every job in `error.details` and submits none. With `--execute`, complete packages are reused and each incomplete job runs again, preserving any partial package.
