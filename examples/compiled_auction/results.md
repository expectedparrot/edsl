# Durable CLI benchmark: eight trading agents

On this Apple M4 Pro, the final CLI implementation ran the auction's persisted
game loop **1.44× faster with Rust**. The earlier roughly 55× result measured an
in-memory engine loop. Scheduling, rendering, validation and journals are included
here, so that earlier ratio is not an end-to-end performance claim.

| Implementation | Python seconds/game | Rust seconds/game | Python/Rust |
|---|---:|---:|---:|
| Initial CLI integration | 3.840 | 2.566 | 1.50× |
| After definition-check reuse | 3.307 | 2.295 | 1.44× |

Each entry is the median of five measurements, each averaging two games. Backend
order was shuffled within each measurement. Warmup games were excluded. These are
separate sequential batches on a shared host: the before/after differences are
descriptive, not a controlled estimate of the optimization's causal effect.

For the final implementation, the observed range of two-game averages was
3.283–3.370 seconds for Python and 2.269–2.367 seconds for Rust. Including the
entire CLI process, file loading, engine preparation and exports, medians were
**3.727 versus 2.756 seconds per game**, or **1.35×**. Rust preparation was warm
and cache-backed (median 0.045 seconds per invocation); it is excluded from the
per-game column above and included in full CLI time. Cold toolchain installation
and compilation are not represented by that preparation figure.

## Game and checks

Eight trading agents submit 64 sequential orders/cancellations, followed by a
scripted close task. Buyers and sellers use native serialized strategy machines.
All matching and settlement are native shared-state expressions. The final game
has 14 completed trades and preserves 20,000 cash and 400 units. See the
[construction and game description](README.md) for endowments, quote targets,
information visibility and schedule.

Across the two measurement batches, **48 complete games / 3,072 trading decisions**
matched in actor views, accepted actions, logical state-event histories and private
strategy decisions. This includes the warmup games. Equality excludes random
workflow IDs and wall-clock timestamps. The first CLI runs also matched all 64
actor views, inputs and intermediate states, and the final state of the earlier
in-memory benchmark. This is parity on the tested deterministic workload, not a
proof for every experiment or numeric input.

The checked-in CLI-only construction recipe was executed in a fresh directory;
its serialized experiment exactly matched the benchmark input. No Python player
callbacks, LLM services or hosted servers were used.

## Profile-guided change

A separate two-game Rust profile identified repeated serialization and definition
checking as a substantial Python cost. Five calls to experiment validation made
1,290 definition-fingerprint calls, spending 3.014 cumulative profiled seconds in
those calls. Reusing each definition's fingerprint **within one validation pass**
reduced this to 10 calls and 0.022 profiled seconds. Each later validation pass
starts fresh. Tests verify that changed definitions are still rejected, and that
Boolean/integer edits cannot pass through Python's `True == 1` equality behavior.

SQLite operations were a smaller component in that profile. This change therefore
keeps the durable execution contract; no new in-memory workflow mode was added.
Further profiling can target per-action workflow serialization and survey rendering.
Profiler overhead changes absolute timings and the relative weight of Python work;
profiled runs are excluded from all benchmark medians.

## Evidence and reproduction

- [Final timings](results/optimized/summary.json) and [all samples](results/optimized/samples.json)
- [Baseline timings](results/durable/summary.json) and [all samples](results/durable/samples.json)
- [Parity and CLI construction verification](results/verification.json)
- [Initial comparison with the in-memory game](results/initial-parity.json)
- [Profile call counts](results/profiles.json)
- [Environment](results/optimized/environment.json)

Measurements were taken on 2026-12-23, macOS 15.7.7 arm64, Python 3.12.7 and Rust
1.100.1. The environment files record the working tree's base commit before these
feature changes were committed; the implementation and executable construction
recipe are included in this PR. Full SQLite journals, CLI receipts and profiles
were retained locally under `experiment-pilots/2026-12-23-cli-auction/`.

Run the commands in the [README](README.md) from this checkout to reproduce the
experiment and generate a new measurement directory. There are no confidence
intervals or claims about inference-heavy, concurrent or hosted workloads.
