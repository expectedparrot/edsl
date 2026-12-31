# Eight-trader auction through the experiment CLI

This example compares Python and compiled Rust execution of the same saved
experiment, including workflow scheduling, participant observations, private
strategy state, matching, settlement and SQLite journals. It makes no model calls.

## Construct and run

From this checkout, with EDSL and Rust/Cargo installed:

```sh
mkdir -p artifacts/auction
ep orchestration author batch \
  --commands examples/compiled_auction/commands.jsonl \
  --define 'out="artifacts/auction"' \
  --receipts artifacts/auction/construction

ep orchestration run --file artifacts/auction/experiment.json \
  --backend python --iterations 10 --output artifacts/python-games

ep orchestration run --file artifacts/auction/experiment.json \
  --backend rust --iterations 10 --output artifacts/rust-games
```

Use fresh output directories. The checked-in recipe needs no custom Python.
The 216 commands build the survey, participants, native strategy machine,
state bindings and sequential workflow. Inspect/edit `commands.jsonl` before
executing it. After construction, `experiment.json` includes the game and all
strategies. Running it needs no example imports, custom server or Python player
callback. Both backends accept that identical file.

To generate a variant with a different horizon or seed, the optional
`python examples/compiled_auction/prepare.py --output artifacts/variant --cycles 24`
emits another machine, parameters and CLI recipe. It performs no gameplay; run
the emitted recipe with `author batch --commands artifacts/variant/commands.jsonl
--receipts artifacts/variant/construction`.

The source auction is the bundled native definition in
`edsl/examples/shared_state/machine_primitives/double_auction.py`. The preparation
script replaces its view with the actor's own account and public open orders.
Changing that view changes the information players receive. Quote targets and the
rotating schedule are saved as literal data; changing the preparation seed changes
those inputs. Repeated games retain the chosen seed and reset state.

## Rules and strategy

Four buyers start with 5,000 cash and no inventory each. Four sellers start with
100 units and no cash each. Orders trade one unit at the resting quote's price,
with price then arrival priority. A trader may have one open order. Commands
support buying, selling, cancellation and holding; settlement conserves 20,000
cash and 400 units. A final scripted administrative task closes the book.
There are eight trading agents plus that settlement participant.

Each trader's strategy is the same serialized machine, with its own private
`visits` counter. Participant traits provide side, identity and a quote-target
sequence. Targets become more aggressive over time, bounded by buyer reservation
values 75/80/85/90 and seller values 45/50/55/60. A deterministic jitter perturbs the
targets. The machine cancels an outstanding order; otherwise it accepts a favorable
quote or posts its target, subject to cash/inventory. It observes no opponent's
private account or strategy state.

All actions are sequential. Each turn reads the state after the preceding accepted
submission. The first trader rotates each cycle. Eight cycles produce 64 trading
decisions, followed by one close task. Seed 1729 produces 14 trades. The native
strategy and saved schedule reproduce the inputs, intermediate states, views and
final settlement of the earlier in-memory auction benchmark.

## Measure through the CLI

```sh
python examples/compiled_auction/benchmark.py \
  --file artifacts/auction/experiment.json \
  --output artifacts/measurements --samples 5 --iterations 2
```

The harness invokes `ep orchestration run` through the same Python entry point,
checks the JSON envelopes, and saves every receipt. One two-game warmup for each
backend precedes five measurements in shuffled backend order. Each measurement
contains two independent runs sharing a prepared engine. The reported per-game
statistic is the median of those five two-game averages. Full CLI wall time,
backend preparation and per-game times are retained separately.

Every game's logical state-event trace, actor observations, private strategy
states, proposals and accepted responses must match. Random workflow IDs and
wall-clock timestamps are excluded from equality. The full audit databases remain
in each run directory. `samples.json`, `summary.json`, `parity.json` and
`environment.json` are compact portable evidence.

For profiling, invoke the same CLI under Python's profiler; do not mix profiled
measurements into the timing sample:

```sh
python -m cProfile -o auction.profile -m edsl orchestration run \
  --file artifacts/auction/experiment.json --backend rust \
  --iterations 2 --output artifacts/profile
python -m pstats auction.profile
```

See [the measured results](results.md). These describe this synthetic workload on
one host, not inference latency, hosted performance or a statistical study of
human/LLM trading behavior.
