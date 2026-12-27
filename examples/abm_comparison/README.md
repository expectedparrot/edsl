# Running the JuliaDynamics comparison with EDSL

These [three model definitions](./__init__.py) implement the small and large
cases in [ABMFrameworksComparison at 5ef9bf4](https://github.com/JuliaDynamics/ABMFrameworksComparison/tree/5ef9bf4fe05945688a10f7818d7e089fb88e34c3).
Each is a serializable EDSL simulation plan. All six use the general typed Rust
compiler. The executable accepts `--seed N` to vary the trial seed without
recompiling. The compiler selects optimizations from expression types,
access patterns and mutation rules. It never dispatches by benchmark name.

## Optimized comparison

With the opt-in SplitMix64 protocol, EDSL took **1.03× the time of
Agents.jl** and **1.87× the time of Ark.jl**. These are geometric means
of six workload ratios with equal weight per case. EDSL was faster than
Agents.jl on both Flocking sizes and large WolfSheep. Ark.jl was faster on
all six cases. Small Schelling had the largest gap to Agents.jl at 1.73×.

Median milliseconds per simulation, 100 trials per case. The last two
columns divide optimized SplitMix64 time by Julia time. Below 1× means
EDSL ran faster.

| Workload | Original SHA | Optimized SHA | Earlier SplitMix64 | Optimized SplitMix64 | Agents.jl | Ark.jl | vs Agents | vs Ark |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Schelling small | 13.41 | 7.39 | 3.12 | 1.45 | 0.84 | 0.71 | 1.73× | 2.05× |
| Schelling large | 211.83 | 64.89 | 45.29 | 18.96 | 15.20 | 12.94 | 1.25× | 1.47× |
| Flocking small | 24.39 | 9.83 | 13.95 | 3.27 | 4.32 | 3.17 | 0.76× | 1.03× |
| Flocking large | 85.55 | 30.40 | 54.57 | 19.06 | 25.26 | 12.07 | 0.75× | 1.58× |
| WolfSheep small | 12.31 | 9.96 | 3.70 | 1.35 | 1.17 | 0.47 | 1.15× | 2.84× |
| WolfSheep large | 679.97 | 330.86 | 137.36 | 47.09 | 54.86 | 15.38 | 0.86× | 3.06× |

### How much came from the compiler?

The following speedups use the geometric mean across the six workloads.

- Keeping the default SHA-256 stream gave a **2.17× speedup**. This
  comparison includes the equivalent radius query in Flocking.
- Keeping SplitMix64 gave a **2.82× speedup** over the first version
  with that protocol. That build already had the first map optimizations.
- Switching from original SHA-256 to optimized SplitMix64 gave a
  **8.77× speedup**. Changing the random stream changes trajectories
  and can change how much work there is,
  especially as animals are born or die. This comparison combines both
  effects.

We reran archived executables for the [original comparison](https://github.com/expectedparrot/edsl/commit/acd39b2523f08771c815638e7da85be33d39e8ed)
and the [first SplitMix64 version](https://github.com/expectedparrot/edsl/commit/59d6e08ba6d03aadce223ebbc1d22277a295f9b7)
alongside the [optimized compiler](https://github.com/expectedparrot/edsl/commit/8858c0ceb0e9f2fa692c5c5ce95d924b604cd333).
All 600 final JSON results matched the earlier executable byte for byte
within each protocol, for 1,200 matched pairs. This checks equivalence
between EDSL builds. The Julia implementations use their own generators
and differ in some initialization and update details.

We ran Julia and the EDSL builds sequentially on the same Apple Silicon
host after the test suite finished. Each used one thread. Julia used the
upstream scripts without model changes, with Distributions added to the
local Julia project. The scripts use the lower middle observation. The
EDSL runner averages the two middle observations. Small differences can
reflect timing noise. The original multi-framework results below came
from a separate run.

## Reproduce the EDSL measurements

Run from the EDSL checkout with the development environment and Cargo available.

```sh
python -m examples.abm_comparison --runs 100 --out artifacts/abm_comparison/sha256
EDSL_TEST_RUST=1 python -m pytest --confcutdir=tests/sharedstate -q tests/sharedstate/test_abm_comparison.py tests/sharedstate/test_within_radius.py
```

The [runner](./__main__.py) saves each plan, the first trial's final state,
per-seed timings, a SHA-256 digest of every result and a summary CSV.
Each executable runs a single trial at a time with `--workers 1 --require-typed --timing`. It runs one warmup and
checks that repeating the seed gives byte-identical output. A fixed generator
samples 100 distinct seeds without replacement from 1 through 10,000. The
timer includes reading embedded constants, randomized placement, stepping
and recording final state. Python plan construction, compilation, executable
startup, JSON export and validation are outside the timer.

To test the same rules with the opt-in simulation random stream, run

```sh
python -m examples.abm_comparison --protocol splitmix64 --out artifacts/abm_comparison/splitmix64
```

This uses keyed SplitMix64 draws and positional Fisher–Yates shuffles. The
new expressions appear in each saved plan. The trial seeds and workload
sizes stay fixed, but the resulting trajectories can differ. The default
`--protocol sha256` keeps the original random stream.

To check an optimization against a saved run, use the same protocol,
number of trials and platform. For example, after changing the compiler run

```sh
python -m examples.abm_comparison --protocol splitmix64 --runs 100 \
    --verify-against artifacts/abm_comparison/splitmix64 \
    --out artifacts/abm_comparison/recheck
```

This checks the exact seed set and the digest of each final JSON result,
including key order. Verification runs outside the timer. A mismatch can
indicate a changed trajectory or serialization. The benchmark records the
last round only. The separate tests compare all rounds of smaller runs
with Python and allow a small tolerance for floating-point differences.

## What the compiler changes

- Decimal map keys can use direct indexes. A complete constant table with
  keys `"0"` through `"n-1"` can become a vector for point lookups. A map
  of integer values with a common default can also get a dense read index.
  Ordered iteration and noncanonical keys such as `"02"` retain their meaning.
- Deleting a map entry leaves a gap until compaction. This keeps live
  entries in their original order without moving the entire tail on each
  death. A command can reuse a list buffer for updates. When two writes
  target the same entry, both expressions still read the original list.
- A machine can request `within_radius` on a map of records. For a map
  updated only with `put` on a single machine instance, Rust can update a
  spatial grid incrementally. Candidate cells contribute bit masks over
  insertion positions. Iterating set bits preserves summation order even
  after a move across a periodic boundary. The exact distance test still
  determines membership. A fold can consume the records by reference.
- The SplitMix64 protocol is a separate modeling choice. The compiler
  reuses the fixed seed and scope prefix and fills in the changing
  round, step, machine and index for each draw. Serialized plans state
  which random expressions to use.

For example, this expression can replace a full scan that selects all
records within five units of the current point on a 100 by 100 torus.

```python
from edsl.sharedstate import field, local, within_radius

me = local("me")  # bound by the enclosing machine expression
nearby = within_radius(
    field("positions"), me.get("x"), me.get("y"), 5.0,
    width=100, height=100, periodic=True,
)
```

The query includes the point itself. In Flocking, the fold skips records
with the same ID. The machine specifies visibility, steering and movement.
The compiler chooses how to find the candidates.

## Original local comparison

Median milliseconds per simulation over 100 runs on the same Apple Silicon
host. Lower is faster. These are local measurements. Some benchmark processes
and builds overlapped, so small differences should be treated cautiously.

| Workload | EDSL Rust | Agents.jl | Ark.jl | MASON | NetLogo | Mesa |
|---|---:|---:|---:|---:|---:|---:|
| Schelling small | 15.56 | 0.87 | 0.72 | 1.66 | 13.18 | 24.32 |
| Schelling large | 210.88 | 15.85 | 13.25 | 36.25 | 309.70 | 431.46 |
| Flocking small | 24.54 | 4.92 | 2.88 | 7.20 | 54.46 | 417.16 |
| Flocking large | 85.33 | 26.07 | 11.38 | 20.13 | 492.31 | 1297.64 |
| WolfSheep small | 12.40 | 1.20 | 0.49 | 6.63 | 13.02 | 8.54 |
| WolfSheep large | 718.08 | 57.80 | 15.83 | 834.05 | 355.96 | 161.87 |

### Why the WolfSheep comparison changes

The [Mesa benchmark](https://github.com/JuliaDynamics/ABMFrameworksComparison/blob/5ef9bf4fe05945688a10f7818d7e089fb88e34c3/WolfSheep/Mesa/benchmark_wolfsheep.py)
calls `model.step()` 100 times. Its [grass patches](https://github.com/JuliaDynamics/ABMFrameworksComparison/blob/5ef9bf4fe05945688a10f7818d7e089fb88e34c3/WolfSheep/Mesa/agents.py)
schedule regrowth on a separate event clock. In a paired check on the 100 EDSL
seed values, direct stepping left that clock at zero and both species extinct
in all 200 runs. Running the same model through `model.simulator.run_until(100)`
advanced both clocks to 100. No trial ended with both species extinct.

| Paired check, median ms | Mesa direct steps | Mesa with events | EDSL with regrowth |
|---|---:|---:|---:|
| Small | 7.97 | 25.99 | 12.40 |
| Large | 169.43 | 1229.22 | 718.08 |

The paired check alternated which Mesa method ran first. It used varying seeds.
The upstream Mesa timing setup reseeds its generator each time, so its original
numbers appear separately above. Even with events, Mesa uses four neighboring
cells and EDSL uses the declared eight. The clock check isolates a difference
in the amount of work done. It does not establish identical dynamics.

## What is represented

- [Schelling](https://github.com/JuliaDynamics/ABMFrameworksComparison/blob/5ef9bf4fe05945688a10f7818d7e089fb88e34c3/Schelling/DECLARATION.md) runs 20 rounds with exactly 1,000 or 8,000 residents divided evenly between groups. A resident compares its live same-group count to the threshold. If it moves, its old site immediately becomes a vacancy. The bounded grid uses shared offset lists for cells with equivalent boundary conditions. Mesa samples occupancy and group membership.
- [Flocking](https://github.com/JuliaDynamics/ABMFrameworksComparison/blob/5ef9bf4fe05945688a10f7818d7e089fb88e34c3/Flocking/DECLARATION.md) runs 100 rounds with 200 or 400 birds. Each turn queries the current flock and uses the shortest periodic displacement for distance and steering, as in the Agents.jl implementation. Initial velocities are unit vectors. NetLogo uses a different steering rule and moves in a separate phase.
- [WolfSheep](https://github.com/JuliaDynamics/ABMFrameworksComparison/blob/5ef9bf4fe05945688a10f7818d7e089fb88e34c3/WolfSheep/DECLARATION.md) runs 100 rounds with separate sheep and wolf maps. Each phase snapshots its own activation list so newborns wait for their next turn. Position lists track prey. A per-cell deadline represents grass availability. EDSL follows the declaration's initial energy bounds and separate death thresholds for sheep and wolves.

Each run checks the seed, round count, absence of rejections and model-specific
invariants. The tests compare full histories of smaller plans against Python.
Different frameworks use different random streams, initialization rules and
timing boundaries. These times compare implementations of related workloads.

## Reference environment

The [upstream runner](https://github.com/JuliaDynamics/ABMFrameworksComparison/blob/5ef9bf4fe05945688a10f7818d7e089fb88e34c3/runall.sh)
lists the commands for each framework. The local run used Julia 1.11.5 with
Agents.jl 6.2.10, Ark.jl 0.5.1 and Distributions 0.25.118 for compatibility,
Python 3.12.7 with Mesa 3.2.0, MASON 22, NetLogo 6.4.0, OpenJDK 25 and
Rust 1.100.1. The Julia and Mesa columns use their scripts' reported middle
order statistics. For MASON and NetLogo a local wrapper took numeric medians
of the 100 underlying times, avoiding Linux-specific shell utilities. MASON
started with seed 42 and used its repeat option. NetLogo used the suite's
Julia seed sequence and one headless thread.
