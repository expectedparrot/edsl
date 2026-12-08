---
name: edsl-orchestration
description: Design, validate, run, and recover durable EDSL respondent workflows spanning human and AI participants. Use for multi-step assignment, branching, fan-in, repeated work, and Humanize delivery.
tags: [edsl, orchestration, respondent-workflows]
---

# EDSL respondent orchestration

For CLI construction, read [incremental authoring](references/cli-authoring.md).
It covers typed template overrides, derived payoff formulas, private decisions,
participant-relative feedback and no-model-call rehearsals.

For experimental-economics protocols, start with `ep orchestration templates list`
and `templates show NAME`. `templates build NAME --parameters JSON --output FILE`
expands a data-only template into a portable WorkflowExperiment. Add
`--ai-players N --model MODEL --service SERVICE` for mixed delivery. Run
`templates rehearse NAME --output DIRECTORY` to verify saved decisions, payoffs,
information exposure and invalid-response cases without model calls. A new template
can be supplied as a JSON path; do not write custom Python or server callbacks to
configure a game that the data templates support.

Use `edsl.workflows` when a study is a durable graph of respondent work: who
gets each step, when it becomes ready, which earlier answers it can observe,
and how completion or retries release later work. This is the respondent
orchestration API. For research-task evidence gates managed with `ep workflow`,
see `edsl:edsl-workflow-gates`.

Start with `Workflow` to author steps and dependencies. Use conditions, quorum
completion, derived values, and bounded repeats only when the protocol requires
them. Route participants with an `ExecutionPlan` to `human`, `llm`, or
`scripted` executors. Use shared state when transitions need durable common
state across interviews; see `edsl-shared-state` for its Machine and scope
contracts.

To show a previous participant’s actual answer in another step, put the earlier
step handle’s `review.answer("note").template` in the later question text and
declare `after=review`. For an optional step, its answer reference supports
`.template_or("No revision requested")`. The join can use `after_settled=`
to proceed when a branch is skipped. A rehearsal that supplies different
answers on each run can bind participants to `human()` and run with
`--responses` locally. The `scripted` executor always uses its embedded answers.

Verify the saved render for each handoff after replay. For example, run
`ep orchestration check-item rehearsal/ --step decision --participant Eden --expect-text "the earlier reader’s exact note"`.
Check a skipped assignment with `--expect-status skipped` and a committed
submission with `--expect-answers '{"decision":"Accept"}'`.

For repeated participant decisions, declare `participant_history` on the receiving
step. It recalls only selected questions from that recipient's own completed
ancestor work, including the saved question text and their answers. Use
`ep orchestration set-history --help` to edit a saved experiment without Python.
For a mixed public-goods game, `ep orchestration demo --ai-players 3 --model MODEL
--service SERVICE --history previous-round --output mixed.json` saves the entire
protocol and executor plan as data. Audit history with `check-item`; do not infer
model memory merely because steps run in sequence.

For portable bundles, use `WorkflowExperiment` to combine the compiled workflow,
state maps, participants, and executor plan. Validate and inspect the serialized
bundle before execution. Choose `ep orchestration run` for scripted/LLM runs or
answer replay. Choose `serve` for local browser delivery with human, scripted,
and LLM participants, or `start`/`sync`/`status` for Humanize email delivery. Read
[CLI lifecycle details](references/cli-lifecycle.md) before starting a run,
especially when model calls or participant invitations are involved.

The API and serialized format are experimental and versioned. Preserve the
experiment definition, output directory, and instance ID when resuming. Use the
same replay answer file on every replay-driven resume. Read
[workflow authoring and execution](references/authoring-and-execution.md) for
the object model and durable-run invariants.

See the [worked workflow examples](references/examples.md) for a sequential
respondent flow with a shared-state read/write. Fetch this reference with
`ep skills show edsl-orchestration --reference references/examples.md`.
