# Orchestration CLI lifecycle

All commands accept portable `WorkflowExperiment` JSON created with
`experiment.save("experiment.json")`. The namespace is `ep orchestration` to
distinguish respondent orchestration from the separate `ep workflow` task-gate
commands.

## Validate, inspect, and run

```bash
ep orchestration validate --file experiment.json
ep orchestration inspect --file experiment.json
ep orchestration run --file experiment.json --output run/
```

`validate` checks the workflow, participants, state maps, and executor bindings.
`inspect` summarizes steps, questions, assignments, dependencies, state maps,
and executor routes. Neither command makes model calls.

`run` advances scripted and configured LLM work. LLM executors may make
provider calls. To replay non-scripted work without model calls, supply a JSON
array of rows with `step`, `participant`, and `answers` keys:

```json
[
  {"step": "propose", "participant": "Amina", "answers": {"activity": "A hike"}},
  {"step": "approve", "participant": "Boris", "answers": {"approved": "Yes"}}
]
```

Pass it using `--responses responses.json`. Scripted executors use the literal
answers embedded in the experiment. On a replay-driven resume, pass the same
answer file again so the run does not switch back to configured LLM execution.
Resume with the same experiment, output directory, and `--instance-id`:

```bash
ep orchestration run --file experiment.json --output run/ --responses responses.json --resume
```

The default instance ID is `experiment`. The run directory holds the pinned
`experiment.json`, workflow and state databases, and `completion.json` after a
declared pause or completion. Use a new or empty output directory for a new run.

## Humanize delivery

Start a fresh all-human experiment without sending invitations:

```bash
ep orchestration start --file experiment.json --output human-run/
ep orchestration status --output human-run/
```

The start command requires every participant to resolve to the `human`
executor and every Agent to have a non-empty `email` trait. It creates a pinned
experiment and `run.json` manifest. It refuses a non-empty output directory.

After the user has authorized sending invitations and Expected Parrot
authentication is configured, call `sync`:

```bash
ep orchestration sync --output human-run/
```

Each `sync` call sends currently ready Humanize surveys, imports completed
responses, and dispatches newly unlocked work. Call it again to check for later
responses. `status` reports the instance status, item IDs, participant IDs, step
names, item states, and event count. This Humanize path does not support mixed
human and LLM delivery, a generic Humanize configuration, or arbitrary delivery
adapters. Use the live browser path below for local mixed-executor experiments.

## Live browser delivery

```bash
ep orchestration demo --output public-goods.json
ep orchestration validate --file public-goods.json
ep orchestration serve --file public-goods.json --output live-run/
ep orchestration serve --file public-goods.json --output live-run/ --resume
```

`demo` creates an all-human public-goods game with scripted settlement by default.
Pass `--ai-players 3 --model MODEL --service SERVICE` for three AI players per group
and one human in a four-player group. `--model-parameters` accepts a JSON object.
The default `--history previous-round` recalls each player's own completed feedback
in the next contribution; `all-rounds` recalls all previous feedback and `none`
omits recall. All choices are saved as portable data; no custom Python is required.
`serve`
accepts portable experiments with human, scripted, and LLM executor bindings.
It requires `edsl[services]`, binds to localhost, and prints one JSON startup
receipt containing private participant links. The links are also saved in
`participant-links.json`. Human participants need names but not email traits.
Use a separate browser context per participant. Hosted LLM bindings make provider
calls; scripted bindings do not. Keep the server process running.

Resume with the same definition, directory, and instance ID. Preserve `live.json`,
the pinned experiment, and all workflow/state databases. The renderer supports
straight-line forms with numerical, free-text, multiple-choice, yes/no,
linear-scale, checkbox, budget, and fixed-row matrix questions. Matrices require
exactly one listed option per row; permissive or randomized matrices are not
supported. Put routing, state operations, and prior
answer handoffs on workflow steps. Unsupported presentation features fail
explicitly. Configure releases, deadlines, and expiry actions with
[`ep orchestration author timing`](cli-authoring.md). This local rehearsal
runtime does not provide public hosting or automatic dropout handling.

For any saved experiment, add or replace one own-history source on a target step:

```bash
ep orchestration set-history --file experiment.json --step next-decision \
  --source-step previous-feedback --question payoff --output revised.json
ep orchestration set-history --file revised.json --step next-decision \
  --clear --output without-history.json
```

Repeat `--question` for multiple questions. The source must be an ancestor and all
selected questions must exist. Output must be a new file. `inspect` reports the
selections; `check-item` reports the recorded history with source item IDs and the
actual rendered questions. Use a new run directory for a changed definition.

### Recover a failed live AI response

A provider failure or invalid model answer can leave the live instance failed.
An ordinary `--resume` preserves that failure. After inspecting the saved Results,
stop the owning server and explicitly retry unaccepted LLM items:

```bash
ep orchestration serve --file experiment.json --output live-run/ --resume --retry-failed
```

The operator retry preserves participant links, submitted answers, state effects,
original deadlines and attempt history. It allows at most three attempts per item
and rejects attempts to replace an accepted submission. Retries add response-format
guidance to a copied agent, archived in Results. Single-option acknowledgements use
neutral execution instructions so a role persona cannot turn Continue into a new
decision. Neither behavior changes the pinned agent definition or market rules.

## Replay order and early completion

For `ep orchestration run --responses`, the response array defines submission order
among currently ready assignments. All assignments in the batch are opened before
submission, preserving their initial private views. First-match and quorum
completion can supersede peers in that batch; those assignments need no replay
answer and are not started or submitted afterward.

Without replay, local scripted execution uses ready-item order. LLM batches retain
all returned model responses in `model-calls.jsonl`; a result superseded before
submission is labeled `disposition: "superseded"`, with an abandoned attempt and
no accepted answer or state write. Batch receipts count `superseded_results`.
Returned result order determines submission order in this batch path, **not model
response latency**. Use the live host when real arrival timing is part of the
experiment. Neither mode interprets discarded model output as an accepted choice.
