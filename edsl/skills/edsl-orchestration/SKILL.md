---
name: edsl-orchestration
description: Design, validate, run, and recover durable EDSL respondent workflows spanning human and AI participants. Use for multi-step assignment, branching, fan-in, repeated work, and Humanize delivery.
tags: [edsl, orchestration, respondent-workflows]
---

# Route work between respondents

In `edsl.workflows`, define steps and dependencies with `Workflow` and assign `human`, `llm` or `scripted` executors with an `ExecutionPlan`. Bundle the compiled workflow, state maps, participants and plan in a `WorkflowExperiment`.

For offline deterministic strategies and neural-network players, use `orchestration players set` with `--machine` or `--adapter`. Native machines are embedded data; external implementations are supplied explicitly through `run --players`. See [the player contract and replay guarantees](references/players.md).

Use `orchestration run --backend rust` to compile game-state and machine-player definitions. Add `--iterations N` for isolated repeated runs sharing one worker. Python remains the default. See [execution backends and resume](references/backends.md).

For a handoff, insert `review.answer("note").template` in the next question and set `after=review`. For a branch that may skip, use `.template_or("No revision requested")` and `after_settled=`. Rehearse variable replies with `human()` and local `--responses`. Scripted executors always use embedded answers.

```bash
ep orchestration check-item rehearsal/ --step decision --participant Eden --expect-text "the earlier reader’s exact note"
```

Use `--expect-status skipped` or `--expect-answers` to check the recorded outcome. Use `run` for scripted/LLM execution or replay, and `start`, `sync`, `status` for Humanize delivery. Resume with the same definition, instance ID, output directory and replay file.

For experimental-economics games, run `ep orchestration templates list`, `show NAME`, `build NAME --parameters JSON --output FILE` and `rehearse NAME --output DIR`. These expand data-only templates into a `WorkflowExperiment` and rehearse payoffs and information exposure without model calls. Supply a new template as a JSON path instead of writing Python callbacks. Declare `participant_history` to recall a recipient's own earlier answers (`ep orchestration set-history`). Use `orchestration add-readiness --file FILE --output READY_FILE` after choosing executors to compile an all-human arrival barrier into ordinary steps. Generate presentation sidecars after that transformation. Use `serve` for local browser delivery to human, scripted and LLM participants.

For a compatible Coopr host, `ep orchestration hosted` publishes definitions,
launches fixed-seat runs, exports records, and claims frozen LLM interviews as
Jobs packages. Start with `hosted validate --file experiment.json` to inspect
host compatibility and limits without creating a deployment or run.
Use `hosted work RUN_UUID --output worker --execute` to drive
LLM seats with remote job receipts and lease renewal, or run individual Jobs
with `ep run` and submit their Results using `hosted submit`.
Use `hosted jobs` for paginated cost/acceptance evidence. Use `hosted links` and
`hosted replace-link` to recover a human seat with a guarded, private receipt.
Use `hosted export RUN_UUID --output run.ep` for a FileTree containing the full
run evidence, an offline protocol walkthrough, and an interactive run review;
choose a new path per snapshot. Use `hosted review --file run.ep --output run.html`
to inspect an existing JSON or FileTree export offline, including accepted answers,
timeout defaults, recorded displays, model evidence, and interventions.
Use `hosted results --file run.ep --step 'STEP_PATTERN' --output choices.ep` to
project compatible steps locally. Keep status/source columns when analyzing
choices: rows include unanswered assignments and explicitly labelled timeouts.
Read the [hosted lifecycle](references/hosted-lifecycle.md) before
execution; claims expire and model work uses the active inference environment.

[Incremental CLI authoring](references/cli-authoring.md) · [CLI lifecycle](references/cli-lifecycle.md) · [Authoring and durable execution](references/authoring-and-execution.md) · [Worked examples](references/examples.md). Shared machine state uses `edsl:edsl-shared-state`. Project sign-offs use `edsl:edsl-workflow-gates`.

## Multi-agent conversations and private follow-up surveys

Use the [rounds example builder](scripts/rounds.py) for two offline rehearsals. The negotiation pauses after the first speaker. The panel survey returns each person’s prior answer alongside reviewed group feedback. [Replay and privacy checks](references/rounds.md) cover stable identifiers, private renders and resumption.
