# Offline machine and neural-network players

Run from a fresh copy of this folder with the feature branch's `ep` installed:

```sh
bash build.sh
```

The script constructs a three-round Battle of the Sexes game and its players
through the CLI, validates it, runs two alternating machines, then replaces one
seat with a tiny neural network and replays the mixed game without inference.
`network.py` implements only a player. Game rules and the alternating strategy
are constructed entirely with `ep`; no experiment-specific Python is needed.
The example network has fixed illustrative weights. It is not trained and is
not evidence about effective play.

The machine has private `next` and `answer` fields. Its `decide` command receives
an observation, emits an answer, and alternates Opera/Football on decision steps.
Feedback acknowledgements leave its next choice unchanged. Each participant has
an independent instance of this same definition.

`machines.json` embeds the entire machine definition. `mixed.json` instead names
`tiny-network-v1` for player 2 and saves its configuration and initial state.
`bindings.json` explicitly tells this local run which command implements that
identifier. Loading or validating `mixed.json` does not execute `network.py`.
The command runs with your local permissions. Relative `cwd` is resolved against
the bindings file; command arguments are passed literally, without a shell.

Look in each run directory:

- `experiment.json`: frozen experiment and executor definitions.
- `player-decisions.jsonl`: authorized observations, prior private state, proposed
  answers, next private state, and the current work-item status.
- `responses.json`: accepted answers, in submission order, for `--responses` replay.
- `player-adapters.json`: runtime binding provenance; it does not archive weights
  or verify that a Python callable or model file is unchanged.
- `workflow.sqlite`: authoritative decision journal and game transcript.

Compare `mixed-run/responses.json` with `replay/responses.json`: they should match.
You can remove the network script and weights before replay. To rerun inference,
you need the original code, weights and dependencies. Archive those separately
and put their version/checkpoint identifiers in the player configuration.

For larger models, instantiate a callable once in Python and pass it through
`experiment.run(..., players={"tiny-network-v1": player})`. The command adapter
starts one process per decision; a resident Python adapter can keep weights in
memory and return its recurrent state as JSON or an external checkpoint reference.
See [the player contract](../../edsl/skills/edsl-orchestration/references/players.md).
