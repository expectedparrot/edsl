# Offline experiment execution backends

The same saved experiment can execute its native game-state machines and
state-machine players with either the Python interpreter or compiled Rust:

```sh
ep orchestration run --file experiment.json --backend python --output python-run
ep orchestration run --file experiment.json --backend rust --output rust-run
```

`--backend` selects execution at run time. It does not change the experiment's
serialized definition. Python is the default and needs no Rust installation.
Rust requires Cargo and may download locked dependencies. Compilation uses the
existing private EDSL artifact cache (`EDSL_RUST_CACHE_DIR` overrides its location).
All distinct machine definitions are compiled together once, and one persistent
worker serves the whole run. Unsupported capabilities and build failures stop
before creating a run or invoking players; there is no silent Python fallback.
Rust currently uses its standard limits and signed 64-bit integer domain; custom
Python interpreter limits are rejected.

SQLite remains authoritative. State is read in a transaction and sent to Rust for
calculation, then the result is committed through the existing workflow backend.
Reads, views, rejections, finalization, player proposals and accepted answers retain
the same persistence contract. `execution-backend.json` records the backend and
machine fingerprints alongside `experiment.json` and the existing run artifacts.

## Repeated games

```sh
ep orchestration run --file experiment.json --backend rust --iterations 100 --output games
```

For more than one iteration, the output directory must be new. Each game gets
`run-0001/`, `run-0002/`, etc., with its own SQLite files, initial shared state,
player-private state, decisions and replay answers. One compiled worker is reused
across games. `simulation.json` records preparation time separately from per-game
elapsed time, each run's status, and whether the collection was interrupted.
The command's JSON envelope points to that file. A completed command can still
report paused games; inspect `simulation.status` and each `runs[].status`.

Repeating preserves the saved definition, seed and instance ID. Deterministic
strategies therefore repeat the same game; this is not a random-treatment sampler.
Programmatic callables must keep per-game state in their returned JSON state if
they need reset behavior; EDSL cannot reset hidden state inside an external
service or Python object. LLM players still make their configured provider calls;
`--iterations` repeats those calls too. Use recorded `--responses` for no-inference
replay, and `--players bindings.json` for explicitly bound external strategies.

## Resume and replay

Resume a single interrupted or paused run with its original backend:

```sh
ep orchestration run --file experiment.json --backend rust --resume --output games/run-0002
```

Supply the original `--players` or `--responses` input if applicable. A collection
cannot be resumed with `--iterations N`; resume its individual run directories.
The collection receipt describes the original invocation and is not rewritten by
individual recovery commands. Changing the backend on resume is rejected. Older
runs without a backend receipt are treated as Python runs.

To compare a recorded run on another engine, create a new output directory:

```sh
ep orchestration run --file experiment.json --backend python \
  --responses games/run-0001/responses.json --output python-replay
```

Replay bypasses machine-player compilation and all player/model calls, but still
executes the game's shared-state machines. Scripted executors retain their saved
literal-answer behavior. The same response-validity and provenance rules apply
as for ordinary offline execution.

## Python API

```python
experiment.run("one-game", backend="rust")
experiment.run_many("games", backend="rust", iterations=100)

with experiment.runner(backend="rust") as runner:
    runner.run("first-game")
    runner.run("second-game")
```

The context freezes the experiment definition, reuses the compiled worker and
closes it on exit, including exceptions. For replay, construct the context with
`replay=True` and pass `responses=` to each run. External `players=` bindings remain
explicit per-run arguments.

## What the option accelerates

Rust computes native machine transitions, observations, completion and close
effects, including state-machine player decisions. Workflow scheduling, derived
workflow expressions (including payoffs defined there), survey rendering,
SQLite journals, programmatic adapters and LLM/neural inference remain in their
existing runtimes. Hosted/live execution is unchanged.

An in-memory machine benchmark does not predict the speed-up of a persisted run.
Compare the saved timings for the actual experiment; small games can be dominated
by persistence and rendering, and compilation must be amortized across runs.
