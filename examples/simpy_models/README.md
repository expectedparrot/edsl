# Discrete-event simulations in EDSL

A [SimPy process](https://pypi.org/project/simpy/) normally yields an event
and resumes later. In EDSL, a machine command handles the event, changes
state and schedules what happens next. For example, when a service slot
opens, the next waiting customer gets a grant at the same simulated time.
One round processes one event. No rounds are needed for the intervening
seconds or minutes.

The [four models](./__init__.py) use the same `EventCalendar` helper. Each
serializes to a regular `Simulation` with machine fields, expressions and
commands. The [independent SimPy implementations](./reference.py) are
only used for comparison. There is no automatic translation of arbitrary
Python generator functions.

| Example | SimPy concept | EDSL representation |
|---|---|---|
| [Clocks](https://pypi.org/project/simpy/) | Recurring timeouts | The event value is the period. Each tick schedules another tick. |
| [Carwash](https://simpy.readthedocs.io/en/latest/examples/carwash.html) | A resource with limited capacity | A FIFO queue and a count of reserved slots control service. |
| [Bank](https://simpy.readthedocs.io/en/latest/examples/bank_renege.html) | A request racing a patience timeout | Grants, resumptions, deadlines, cancellations and releases have distinct events. |
| [Gas station](https://simpy.readthedocs.io/en/latest/examples/gas_station_refuel.html) | Pumps plus a shared fuel container | A stock level, a queue, inspections and deliveries determine when fuel can flow. |

## Try a capacity grid

From the project root with EDSL installed, run this in Python. Rust and
Cargo are required for the compiled path.

```python
from examples.simpy_models import bank_renege
from edsl.sharedstate import Simulation

plan = bank_renege(seed=42).grid(capacity=[1, 2, 3, 4])
saved = plan.to_json()
restored = Simulation.from_json(saved)
compiler = restored.compile(optimize=True)
assert compiler.is_typed
with compiler.worker(workers=1) as worker:
    for row in worker.run().rows["runs"]:
        print(row["param.capacity"], len(row["finishes"]), len(row["abandoned"]))
```

For these five customers, one teller serves two and three leave. Two
tellers serve all five. This is a single fixed set of arrivals and durations.
Vary the builder's seed to generate another set. Changing the trial seed
after serialization leaves the input records unchanged.

## Follow a transition

The calendar stores pending records ordered by time and then numeric priority
(lower first). Equal keys retain scheduling order, as in
[SimPy's scheduling guide](https://simpy.readthedocs.io/en/latest/topical_guides/time_and_scheduling.html).
Each initial `Event` uses an absolute time. The command evaluates its effects
and successor delays against one snapshot.

```python
from edsl.sharedstate import Event, EventCalendar, append

c = EventCalendar([Event(0, "fast", 0.5), Event(0, "slow", 1.0)])
tick = c.command(
    effects=[append("ticks", dict(time=c.now, clock=c.kind))],
    schedule=[c.after(c.value, c.kind, c.value)],
)
```

Include `c.constants` and `c.fields` in the machine, and use
`c.finished(until=2)` as a view for the plan's stopping condition. The
[complete example](../../docs/en/latest/shared-state/simulation-plans.mdx#discrete-events)
records six ticks. At time 1 the slow tick runs first, since it was
scheduled at time 0. The fast clock scheduled its tick at time 0.5.
A numeric horizon excludes events at that instant. The separate round
limit bounds zero-delay loops. Check for `stop_reason == "until"`.

## Reproduce the comparison

```sh
uv run --with simpy==4.1.2 python -m examples.simpy_models --runs 100 --scale
EDSL_TEST_RUST=1 uv run --with simpy==4.1.2 python -m pytest --confcutdir=tests/sharedstate -q tests/sharedstate/test_event_calendar.py
ep state plan artifacts/simpy_models/bank/plan.json
ep state run-plan artifacts/simpy_models/bank/plan.json --backend rust --output artifacts/simpy_models/bank/general-rust.json
```

The runner saves each plan, reference observations, EDSL tables and timing
samples under `artifacts/simpy_models/`. It checks the four examples against
SimPy and compares the complete EDSL Python tables with the typed Rust
executable and a persistent worker. Each resource grid uses four capacities.

`--scale` adds two comparisons. The first groups 100 clock trials into one
call using `dataclasses.replace(clocks(), repetitions=100)`. The second
schedules 1,000 customers at three arrivals per time unit. Each needs 1.25
units of service and will wait up to 2.5 units for one of three servers.
For this large case the runner checks Rust directly against SimPy, skipping
the Python EDSL interpreter. Both engines record 805 completed visits and
195 departures before service. The comparison checks every timestamp.

## How the compiler speeds up the calendar

The JSON still describes a sorted sequence. When the initial records are
ordered and every write removes the first entry and sorts the remaining
records with any additions by the same ascending keys, the typed compiler
can use a binary heap. This works for ordinary machine fields too. The
compiler never looks for model names. Each new entry receives a sequence
number so simultaneous events with equal priority keep their FIFO order.

Reading the next event takes constant time. Removing or inserting one
costs O(log n) for n pending events. Requesting the full sequence creates a
sorted snapshot, so recording it at every round can be expensive. A write
that can reorder the queue arbitrarily keeps the ordinary sequence path.

## Interpreting the examples

We use the carwash walkthrough's arrivals and omit its cosmetic dirt
readings. The bank draws service and patience for each customer before
execution so changing staffing leaves the inputs fixed. This changes the
random draw order from the original tutorial. The gas station follows
the seed-42 ordering of car and fuel draws. Its two-pump run orders a truck
at 460 seconds, receives 188 liters at 760 seconds and ends with 93 liters.
The two queues at the pumps and the tank can be combined here because pumps
are interchangeable and both queues are FIFO. The reported busy count
measures active fueling. A car blocked on fuel remains in the waiting list.

### Local timing

Median microseconds per workload over 100 measurements on one Apple Silicon
machine with SimPy 4.1.2 and one Rust worker. The inputs were fixed. Each
row covers the complete workload, including all four capacities for grids.

| Workload | SimPy | Warm Rust worker | Fresh executable | SimPy time / warm worker time |
|---|---:|---:|---:|---:|
| Two clocks | 5.04 | 8.27 | 2,281 | 0.61× |
| Carwash grid | 105.52 | 27.62 | 2,223 | 3.82× |
| Bank grid | 114.96 | 26.62 | 2,193 | 4.32× |
| Gas station grid | 288.04 | 35.23 | 2,266 | 8.18× |
| 100 clock trials in one call | 629.44 | 236.33 | 2,624 | 2.66× |
| 1,000 customers | 6,669.19 | 813.00 | 3,755 | 8.20× |

The SimPy timer includes creating environments and collecting observations.
The worker timer includes Python communication and JSON decoding. A fresh
executable also pays for process startup. All timings exclude building the
plans, compilation and input generation. The runner additionally records
the fresh executable's internal timer as `rust_us`.

The six-tick clock run is faster in SimPy. One call for 100 trials spreads
the communication cost across the batch and brings the worker cost to
2.36 µs per trial.

A separate comparison alternated saved builds from before and after the
compiler and worker changes. Over 31 pairs, the 1,000-customer median fell
from 17.07 ms to 0.99 ms through Python (17.2×). The executable's internal
timer fell from 16.64 ms to 0.63 ms over 17 runs (26.2×). The gas station
grid fell from 88.7 to 44.4 µs through Python over 501 pairs (2.0×).
The old and new executables emitted byte-identical JSON on all six paired
workloads, which included a 400-trial gas station run in place of the
batched clock case.

The examples model selected SimPy behaviors. They do not implement its
full API for interruption, preemption or general event combinations.
