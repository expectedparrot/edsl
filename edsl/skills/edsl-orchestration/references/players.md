# Offline player implementations

A workflow's game rules remain serializable independently of how a player chooses
an action. Offline execution supports two additional executor kinds:

- `state_machine`: a native EDSL `Machine`, embedded in the experiment. Each seat
  gets independent private state. Build it with existing `ep state` commands.
- `programmatic`: an adapter identifier, JSON configuration and initial private
  state. Python callables or command adapters are supplied separately at run time.

Attach either to a built experiment:

```sh
ep orchestration players set --file game.json --participant Alice --machine player.json --output automated.json
ep orchestration players set --file automated.json --participant Bob --adapter network-v1 --config network-config.json --initial-state memory.json --output mixed.json
ep orchestration validate --file mixed.json
ep orchestration run --file mixed.json --players bindings.json --output run
ep orchestration run --file mixed.json --responses run/responses.json --output replay
```

Repeat `--participant` for multiple seats. Binding materializes trait selectors
for the fixed roster; participants assigned different players need distinguishable
traits. No roster, questions, visibility rules or payoff rules are edited.
Configure players before adding any human readiness gates.

A native machine must have a command (default `decide`, overridable by `--command`)
with exactly one input, `observation`, and a view named `answers` returning the
question-name-to-answer mapping. The command can update any of its private fields.
The view is evaluated on the proposed next state. Omit completion/close rules:
the experiment controls when the player is asked to act. Rejected transitions
stop execution. Standard Machine validation, typed inputs and runtime resource
limits apply. This reuses the existing language, including its diagrams and CLI;
there is no separate strategy-expression language or Python callback in the data.

## External player contract

In Python:

```python
from edsl.workflows import programmatic

# Bind programmatic("network-v1", config={"checkpoint": "v12"}, initial_state={})
# through the experiment's ExecutionPlan, or use the CLI above.

def policy(request):
    observation = request["observation"]
    memory = request["state"]
    # Run your model using this observation and private memory.
    return {"answers": {"action": "Opera"}, "state": memory}

experiment.run("run", players={"network-v1": policy})
```

A callable receives JSON data, not the coordinator, database, complete experiment,
or another participant's agent. The request is:

```json
{
  "type": "edsl.player.request",
  "version": 1,
  "decision_id": "stable-work-item-id",
  "observation": {
    "step": "round-1",
    "participant": {"name": "Alice", "traits": {}},
    "questions": [],
    "shared_state": {},
    "participant_history": []
  },
  "state": {},
  "config": {"checkpoint": "v12"}
}
```

Questions are the frozen, rendered questions and response schemas. Shared state
contains only the step's declared reads, using their configured views. Participant
history contains only the experiment's declared recall. There is no implicit
full-game history. Structured strategy inputs should be exposed through declared
state reads; question text may also contain the protocol's rendered feedback.

Return `{"answers": {"question_name": "literal answer"}, "state": {...}}`.
Omitting `state` preserves the previous state. Both must be JSON data; neural
weights and other opaque objects stay inside the runtime adapter. Answer keys,
question constraints, response contracts and game-state guards are enforced.
Feedback/administrative steps also require answers; no acknowledgement is inferred.

A command adapter uses the same request on stdin and one response JSON document
on stdout. Bind it explicitly:

```json
{"version": 1, "adapters": {"network-v1": {
  "argv": ["python3", "player.py"], "cwd": ".", "timeout": 60
}}}
```

`cwd` is relative to the bindings file, arguments are literal, and no shell is
used. Commands run as trusted local code with the caller's permissions; the
observation contract is not an operating-system sandbox. Loading, validating,
explaining or replaying an experiment never resolves/imports its adapter.
Use a resident Python callable for heavy model weights; command mode starts a
fresh process for each decision. Use stderr for diagnostics, never stdout prose.

## Persistence, replay and reproducibility

The run has an exclusive local file lock. A player's proposed action and next
state are journaled before submission. Its next decision obtains private state
only from completed submissions, so a rejected/uncommitted action cannot advance
it. Recovery reuses a saved proposal and finishes accepted game effects before
continuing. A rejected saved proposal remains available for inspection and fails
again on resume; correct the player and start a new run rather than silently
rewriting that proposal.

A crash before the proposal is journaled can call an external player again. The
stable `decision_id` lets stateful services deduplicate that request. This is not
an exactly-once guarantee for arbitrary external side effects. For reliable
resume, return private recurrent state rather than relying solely on mutable
in-process memory.

`player-decisions.jsonl` and `responses.json` are derived exports, refreshed on
normal completion and handled failures/resume. SQLite is authoritative after an
abrupt process kill. The decision trace distinguishes pending proposals from
completed submissions. Replay consumes accepted answers and calls no player or
model. Replay does not reconstruct a network's private tensors or rerun inference;
it reproduces the recorded game actions. Do not switch a resumed run between
execution and replay mode.

Offline batches open all ready observations before accepting any answer in the
batch. Offline player submissions follow workflow step order, then participant
name. Mixed LLM batches retain the existing LLM grouping and execute before the
other opened items. Replay
uses recorded submission order. Deterministic players must avoid dependence on
random work-item IDs, wall-clock time or unrecorded random generators. Persist RNG
state or a seed in private state/config when needed. Unchanged code, weights,
dependencies and numeric behavior are still required to reproduce inference.
The runtime-binding manifest detects changed command configuration, but does not
prove identity of command contents, Python callables or checkpoint files.

## Current boundaries

Players currently answer complete flat forms using the browser-compatible question
contract. Put branching, state operations and piped follow-ups in workflow steps;
in-survey routing, instruction entries, randomization and unsupported question
types fail validation rather than being silently ignored.

This executor interface currently runs through `ep orchestration run`, without
a browser or hosted worker. Timed/live-observation games retain the existing
batch-runner restriction. LiveWorkflow rejects these new executors explicitly;
Coopr admission also does not enable them. Neither network training nor Rust
execution is added here. Native machine definitions share the language targeted
by the separate Rust compiler; a future backend can accelerate transitions while
keeping this observation/action and persistence contract.

See `examples/offline_players/` for an entirely CLI-built game and alternating
machine plus a small untrained neural-network adapter.
