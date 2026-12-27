---
name: edsl-shared-state-rust
description: Compile EDSL simulation plans to Rust, benchmark compiled workers and verify Python parity, or compile individual machines to Rust or WebAssembly for reinforcement learning (RL) and self-play.
---

# Compile and simulate EDSL shared state

Start with one serialized machine and a short trace of real commands. For authoring rules, scopes or survey integration, see `edsl:edsl-shared-state`. Keep game rules in the machine. The host owns persistence, concurrent writers and the training loop.

## Choose an execution path

- For a Python simulation, use `machine.session()`. This default needs no Rust toolchain. For a compiled worker, use `machine.session(backend="rust")`. Reuse `machine.compile()` across episodes to avoid launching a worker for each game.
- For a standalone process, generate a native JSON Lines executable. For many candidate moves per decision, generate a Rust project and keep states in memory. For a browser host, choose WebAssembly.
- For RL, start with the [self-play example](scripts/self_play.py) and [training and evaluation guide](references/self-play.md). The guide also covers adapting the Gruntz trainer to another game.

## Compile a whole simulation plan

For authoring discrete-event simulations and SimPy ports, start with `edsl:edsl-simulations`. Use `ep state plan plan.json` for a saved Simulation. `ep state run-plan plan.json --backend rust -o tables.json` runs the complete schedule and parameter grid. Compare against `--backend python`. Plans with `Ask` require the Python EDSL host. Use `ep state run-plan` or `plan.run(backend="rust")` for live decisions and `--replay tables.json` for offline playback. For plans without `Ask`, use `ep state compile plan.json --target native -o experiment` for a standalone executable that writes the result tables to stdout once. Check the exit code. Plans support native and rust source targets. The server and Wasm targets below apply to individual machines or bundles.

For trusted plans, request typed Rust with `ep state run-plan plan.json --backend rust --optimize -o optimized.json` or `plan.compile(optimize=True)`. The default uses the general scheduler. Check the generated executable with `--require-typed` to catch runtime fallback. See [typed plans and event queues](references/typed-plans.md) for a runnable parity check, worker timing and the conditions for compiling a sorted sequence into a heap.

For derived outcomes, [check the measured plan](references/typed-plans.md#derived-outcomes) before benchmarking. To analyze existing saved runs without compiling, use `ep skills show edsl-simulations --reference references/paired-experiments.md`.

## Compile and inspect

Try one target in a fresh location. Replace `--example survey_quota` with a local Machine, SharedState or SharedStateMap JSON file, or a Survey or Jobs package with machine bindings.

```sh
ep state compile --example survey_quota --target rust -o quota-src
ep state compile --example survey_quota --target native -o quota
ep state compile --example survey_quota --target server -o quota-server
ep state compile --example survey_quota --target wasm -o quota.wasm
```

Check the CLI exit code, JSON `status` and `warnings`. Use `data.machines` for the machine keys. An empty `data.native_modules` means the general Rust implementation is available without typed state accessors. Source generation needs only EDSL. Binary builds need stable Rust and Cargo, which may fetch locked dependencies. Wasm needs the `wasm32-unknown-unknown` target. Machine constants are embedded in the artifacts. Keep sensitive builds and the cache private.

## Serve a compiled machine

Use the server target for a standalone loopback HTTP API. Set a private random `EDSL_SERVER_TOKEN` (at least 16 visible ASCII characters) and run `./quota-server --port 0`. Read the JSON startup line for `url`, `docs` and `storage`. Send a bearer token for `/openapi.json` and all session requests. Use `POST /sessions` for a new ID. Discover command paths and input objects from the contract. Inspect `status` even on HTTP 200. The trusted host supplies `X-EDSL-Current` as a JSON object. Keep the token away from participants. Memory sessions end on shutdown. Set `EDSL_SERVER_DATABASE_URL` to a local PostgreSQL database for durable sessions and event logs.

## Check behavior before timing

```python
from edsl.examples.shared_state.machine_primitives.survey_quota import build_machine

machine = build_machine(quota_a=1, quota_b=1)
trace = [
    ("screen", {"respondent_id": person, "group": group})
    for person, group in [("Ada", "A"), ("Bo", "A"), ("Cam", "B")]
]

def replay(engine):
    with engine.session() as s:
        events = s.execute_many(trace)
        return events, s.snapshot(), s.render_view(), s.complete()

expected = replay(machine)
assert [e["status"] for e in expected[0]] == ["applied", "rejected", "applied"]
assert expected[-1]
with machine.compile() as compiled:
    assert replay(compiled) == expected
```

For a new machine, compare intermediate snapshots and actor-specific views with the same `current` context too. A rejected command leaves state unchanged and later steps run. A validation error aborts the batch. Use `execute_many` for known traces and `execute` for feedback-dependent decisions. Use `events=False` only when skipping rejection information is acceptable.

If compilation fails, check the capability error. Registered Python algorithms and some reducers require the Python interpreter. Check signed 64-bit integers, finite floats and string map keys. If results differ, isolate the first divergent step and keep the Python path available while investigating.

## Measure the workload

Time the same inputs and outputs after warmup. Report build and startup separately. Distinguish the in-process Rust library, a persistent worker with JSON transport, and a batch. From the EDSL checkout, run `PYTHONPATH=. python scripts/benchmark_shared_state_rust.py --compare-python` for the bundled game fixtures. For training estimates count simulated candidates, views and terminal checks across whole games. Label extrapolations and state the worker count.
