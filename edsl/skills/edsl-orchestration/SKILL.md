---
name: edsl-orchestration
description: Design, validate, run, and recover durable EDSL respondent workflows spanning human and AI participants. Use for multi-step assignment, branching, fan-in, repeated work, and Humanize delivery.
tags: [edsl, orchestration, respondent-workflows]
---

# Route work between respondents

In `edsl.workflows`, define steps and dependencies with `Workflow` and assign `human`, `llm` or `scripted` executors with an `ExecutionPlan`. Bundle the compiled workflow, state maps, participants and plan in a `WorkflowExperiment`.

Start with `ep orchestration templates list` and `templates show NAME`. Use `templates rehearse NAME --output DIRECTORY` for a local rehearsal or `templates build NAME --parameters JSON --output FILE` to save the experiment. See [incremental authoring](references/cli-authoring.md). Use `serve` for local browser delivery. Declare `participant_history` for repeated decisions and audit with `check-item`.

For a handoff, insert `review.answer("note").template` in the next question and set `after=review`. For a branch that may skip, use `.template_or("No revision requested")` and `after_settled=`. Rehearse variable replies with `human()` and local `--responses`. Scripted executors always use embedded answers.

```bash
ep orchestration check-item rehearsal/ --step decision --participant Eden --expect-text "the earlier reader’s exact note"
```

Use `--expect-status skipped` or `--expect-answers` to check the recorded outcome. Use `run` for scripted/LLM execution or replay, and `start`, `sync`, `status` for Humanize delivery. Resume with the same definition, instance ID, output directory and replay file.

[CLI lifecycle](references/cli-lifecycle.md) · [Authoring and durable execution](references/authoring-and-execution.md) · [Worked examples](references/examples.md). Shared machine state uses `edsl:edsl-shared-state`. Project sign-offs use `edsl:edsl-workflow-gates`.
