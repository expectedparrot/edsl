# Mesa core models in EDSL and Rust

All 11 models from [Mesa’s core gallery](https://mesa.readthedocs.io/latest/examples.html) are implemented as EDSL simulation plans. The comparison source is [Mesa 4.0.0a3.dev, revision 4fcfdda](https://github.com/mesa/mesa/tree/4fcfdda2d88ef626fa71528faae9a2a4318b6dc6/mesa/examples). The separate community catalogue is outside this collection. See [NOTICE](NOTICE) and [LICENSE](LICENSE) for attribution and terms.

Each Python builder creates a serializable design. Rust executes every round, including activation, movement, trades, births and deaths. A compiled executable needs neither Python nor Mesa. The offline gallery plays the actual output tables. It replaces the upstream interactive front ends with a common set of replay controls.

## Build and inspect

Run these commands from the EDSL checkout with EDSL installed and a stable Rust toolchain. Cargo may download locked dependencies on the first build. Use a fresh destination for each build.

```sh
python -m examples.mesa_models all --source --out artifacts/mesa_models
```

Open [the local gallery](../../artifacts/mesa_models/index.html) after building. Choose a model and press Play, or drag the slider. The small graph shows a measure over the full run, and the dot follows the current round. The gallery uses the standard dimensions from the all-model build. Each model directory includes the following files.

| File | Purpose |
| --- | --- |
| `plan.json` | Complete design, initial data, seeds and schedule |
| `run` or `run.exe` | Native executable for the build platform, with the plan embedded |
| `results.json` | Run summary, observations starting at round zero and optional events |
| `rust/src/plan.rs` | Generated scheduling and recording code when built with `--source` |
| `rust/src/machines.rs` | Generated machine transitions and views |
| `rust/Cargo.toml` and `rust/Cargo.lock` | Rebuildable project for a different target machine |

For example, run the compiled model again or build a new design with different parameters.

```sh
artifacts/mesa_models/schelling/run > /tmp/schelling-repeat.json
python -m examples.mesa_models pd_grid --out /tmp/mesa-pd --seed 43 --rounds 25 \
  --options '{"width":25,"height":20,"activation_order":"Simultaneous"}'
```

The Python API also supports parameter grids. In this example all three thresholds start with the same residents. The repetition seed controls their activation and vacancy draws.

```python
from examples.mesa_models import schelling

plan = schelling(width=20, height=20, seed=42, rounds=20)
results = plan.run(backend="rust", optimize=True, grid={"homophily": [0.2, 0.4, 0.6]}, repetitions=3)
for row in results.rows["runs"]:
    print(row["param.homophily"], row["seed"], row["happy"], row["round"])
```

The plan axes available at runtime are `homophily` for populated Schelling boards, `spread`, `check`, `recovery` and `resistance` for the network model, and `enable_trade` for Sugarscape. Other settings are builder arguments. Rebuild with a new seed to resample the initial layout. A standalone executable always runs the design it was built from.

## Model contracts

The default suite runs ten rounds, subject to earlier stopping, and samples the tram once per second until it reaches the terminus. Grid indices follow Mesa’s column-major order, with index `x * height + y`. Agent IDs in maps are text. The standard outputs below also expose individual states where needed to reconstruct the scene.

| Builder | Dynamics | Main result columns |
| --- | --- | --- |
| [conways_game_of_life](cells.py) | Toroidal Moore grid, simultaneous births and deaths | alive |
| [virus_on_network](cells.py) | Random graph of computers, exposure followed by checking, recovery and resistance | state, with 0 susceptible, 1 infected and 2 resistant |
| [schelling](mobility.py) | Residents decide together. Dissatisfied residents relocate in shuffled order on a bounded grid. Vacancies are reused immediately | happy, address, board |
| [boltzmann_wealth_model](mobility.py) | Move to an adjacent cell, then transfer one unit to a random cellmate when possible | wealth, cell, gini |
| [boid_flockers](continuous.py) | Toroidal continuous motion with attraction, separation, alignment and normalization | flock, average_heading in radians |
| [sugarscape_g1mt](sugar.py) | Original 50 × 50 map and mirrored spice layer, harvest, metabolism, starvation and repeated bilateral exchange | traders, count, volume, geometric mean price, trades, harvested |
| [pd_grid](cells.py) | Imitation with cumulative payoffs and sequential, random or simultaneous activation | move, score |
| [epstein_civil_violence](civil.py) | Citizen risk, movement, arrests, jail terms and two neighborhood geometries | active, quiet, arrested, position, jail, arrest_probability |
| [wolf_sheep](ecology.py) | Continuous headings, cell-based predation, optional grass, delayed regrowth, starvation and reproduction | sheep, wolves, animals, grass, ready |
| [alliance_formation](alliances.py) | Same-level bilateral Shapley gains, conflicting offers, persistent parent links and nested groups | agents, groups, count |
| [tram_model](continuous.py) | Closed-form acceleration, optional cruise, braking and dwell on a uniformly spaced route | time, position, speed, acceleration, complete |

## What changed in EDSL

Fixed populations use `Each` and `Gather`. A changing roster can instead live in a machine’s state. The new `Sweep` step snapshots a public sequence at the start of a pass. It calls a command or ordered list of commands on a singleton for each value. Every command sees previously committed changes. The scheduler retains the original sequence for that pass. Empty sequences do nothing.

```python
from edsl.sharedstate import Sweep, View

sheep_turn = Sweep("world", ["move_sheep", "settle_sheep"], View("world", "sheep_order"))
```

In the meadow, each sheep’s movement and feeding determine its energy before settlement. Newborns do not take another sheep turn that round. Wolves can encounter them during the following wolf pass. Each command is individually atomic. For a pass that can remove a future participant, the author must guard that participant’s action, since the snapshot still contains the original ID.

For large tables, `field("people").indexed_get(id)` reads only the selected entry of a named map. `without_key(id)` returns a map with that entry removed. The numeric expression operators `sqrt`, `log`, `power`, `floor`, `sin`, `cos` and `atan2` have matching Python and Rust support. The loader also preserves JSON lists inside constants.

## Verification and limits

```sh
EDSL_TEST_RUST=1 python -m pytest -q --confcutdir=tests/sharedstate tests/sharedstate/test_mesa_models.py
```

The independent reference program requires Python 3.12 or newer. To keep Mesa separate from the working environment, run these commands from the checkout using the same Python interpreter as EDSL.

```sh
ref=$(mktemp -d)
uv pip install --target "$ref" networkx 'mesa @ git+https://github.com/mesa/mesa.git@4fcfdda2d88ef626fa71528faae9a2a4318b6dc6'
PYTHONPATH="$ref:$PWD" python -m examples.mesa_models.reference
```

[Reference checks](reference.py) compare the standalone Rust dynamics with the corresponding Mesa classes on controlled cases. They include all three prisoner’s dilemma schedules, a one-vacancy relocation, forced computer recovery, nested alliances, constrained trading, predation, regrowth, and both short and long tram segments. Where relevant, they align starting states and feed the activation order from the compiled trace to Mesa agents.

EDSL uses keyed draws during play. Mesa uses different random streams. Equal integer seeds across packages therefore need not produce identical trajectories. For independent network exposures, the port computes the probability that every attempt fails and makes one draw per susceptible computer. Sugarscape calculates regrowth from harvest dates. The tram evaluates the exact motion profile at each sample time. It does not implement a general differential-equation solver. Floating-point comparisons use tolerances.

## Measuring the typed compiler

The gallery builder requests `compile(optimize=True)` for its trusted model definitions.
The ordinary Rust backend defaults to the general scheduler. The typed pass
generates Rust population structs, ordered maps, typed loops, shared reads and
incremental updates from the same plan. It skips the general dispatcher’s
per-expression work accounting. Use the general runner for untrusted designs.
Tracing also selects that runner.

After installing the pinned Mesa version above, benchmark a fresh default build.

```sh
python -m examples.mesa_models all --source --out artifacts/mesa_models/optimized
PYTHONPATH="$ref:$PWD" python -m examples.mesa_models.benchmark artifacts/mesa_models/optimized --repetitions 9
```

The benchmark runs one warmup for each implementation, alternates their order
and saves all samples in `samples.json` and medians in `timings.csv`. Each
executable must succeed with `--require-typed` and reproduce its recorded tables.
If you have a previous gallery, pass `--baseline path/to/previous` to also
require matching plans and complete result tables against that build.

The Rust timer includes setup and recording. The process column adds launching
the executable and writing JSON. Mesa includes model construction, stepping
and its usual data collection. Both use the same dimensions, parameters and
step count. Collection detail and random trajectories can differ. The tram
uses closed-form sampling. At tick 155 of the default route, rounding near
the cruise threshold changes acceleration from 2 to 0 one sample earlier in
EDSL. Position and speed agree within numerical tolerance throughout the route.
