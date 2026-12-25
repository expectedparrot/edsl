# Discrete-event simulations in EDSL

A [SimPy process](https://pypi.org/project/simpy/) normally yields an event
and resumes later. In EDSL, a machine command handles the event, changes
state and schedules what happens next. For example, when a service slot
opens, the next waiting customer gets a grant at the same simulated time.
One round processes one event. No rounds are needed for the intervening
seconds or minutes.

The [introductory clocks and all seven gallery adaptations](./__init__.py)
use the same `EventCalendar` helper. Each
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
| [Machine Shop](https://simpy.readthedocs.io/en/latest/examples/machine_shop.html) | Interrupts and a preemptive resource | [Keyed timers](./shop.py) save unfinished production and background work while one technician repairs machines. |
| [Movie Renege](https://simpy.readthedocs.io/en/latest/examples/movie_renege.html) | Shared events and a race for service | [The cinema](./cinema.py) cancels just the customers waiting for a sold-out film. |
| [Event Latency](https://simpy.readthedocs.io/en/latest/examples/latency.html) | Delayed delivery | [A channel](./messages.py) schedules a delivery for each transmission. |
| [Process Communication](https://simpy.readthedocs.io/en/latest/examples/process_communication.html) | Store and broadcast | [Independent FIFO inboxes](./messages.py) let each subscriber receive at its own pace. |

## Start with a process

[The process bank](./process_bank.py) uses a chain of waits, requests and
releases to generate a regular machine. Run it from the repository root with
EDSL, Rust and Cargo installed.

```bash
python -m examples.simpy_models.process_bank
```

Twelve customers arrive one minute apart. Each waits up to three minutes
for a teller. Service takes one to six minutes, sampled separately for each
customer and trial. The four staffing levels share the same 1,000 seeds.
Look in `artifacts/simpy_models/process_bank/` for `plan.json`, `results.json`
and `summary.json`. The results contain event logs for every trial.
The [process guide](../../edsl/skills/edsl-simulations/references/processes.md)
also shows how to start with fixed durations and inspect a single queue.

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
samples under `artifacts/simpy_models/`. It checks the nine workloads against
SimPy and compares the complete EDSL Python tables with the typed Rust
executable and a persistent worker. The carwash, bank and station each
use four capacities. With the delay grid, repair grid, parcel grid and
single runs, there are 25 configurations before the optional scaling checks.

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

### Additional gallery adaptations

The [SimPy examples](https://simpy.readthedocs.io/en/latest/examples/index.html)
motivate each model. We use the same fixed inputs on both sides so that
the timing and order of individual events can be checked exactly.

- **Machine shop.** Three machines produce parts with fixed cycle times.
  A recorded failure schedule takes priority over completions at the same
  instant because both engines register failures first. A second failure
  while a machine is broken has no effect. Repairs take 2, 4 or 6 minutes.
  The technician resumes the interrupted background job after clearing the
  queue. Check `work.fired` to ignore stale completions. The SimPy reference
  uses process interrupts and a capacity-one `PreemptiveResource`.
- **Movie theater.** Each of three films starts with 50 tickets. The counter
  spends half a minute on an unsuccessful request and one minute on a sale.
  Fewer than two remaining seats closes the film. The seed-42 run records 45
  counter visits and 26 customers who leave on a sellout signal.
- **Latency and communication.** The delay grid sends every five time units
  with delays of 0, 5 or 10. The broadcast case varies send times and gives
  two subscribers fixed processing times of 4 and 9 units. Each inbox is
  unbounded. We compare receive order, timestamps and queued message IDs
  at the exclusive horizon. Delivery to a slow subscriber never blocks
  the sender.

### Combine resources in a parcel line

[Five parcels](./parcels.py) compete for space in a bounded FIFO and
service at a priority desk. The dispatch condition is
`AnyOf(AllOf("first", "second"), "deadline")`. It keeps the first matching
payload for each label. A deadline leaves outstanding work running.

```python
from examples.simpy_models import parcel_line

plan = parcel_line().grid(servers=[1, 2], slots=[1, 2])
for row in plan.run(backend="rust", optimize=True).rows["runs"]:
    print(row["param.servers"], row["param.slots"], row["dispatches"])
```

With one server the deadline wins at time 8 and the result contains
`first` and `deadline`. With two servers both parcels finish by time 6.
More buffer space changes producer admission times. It does not change
the dispatch time in this design. The SimPy reference runs with
`Store`, `PriorityResource` and nested condition events. We compare callback
logs, results, request IDs and final queues, including blocked producers.

### Local timing

Median microseconds per workload over 100 measurements on one Apple Silicon
machine with SimPy 4.1.2 and one Rust worker. The inputs were fixed. Each
row covers the complete workload across all listed configurations.

| Workload | SimPy | Warm Rust worker | Fresh executable | SimPy time / warm worker time |
|---|---:|---:|---:|---:|
| Two clocks | 5.23 | 8.35 | 2,221 | 0.63× |
| Carwash grid | 118.08 | 32.04 | 3,053 | 3.69× |
| Bank grid | 121.35 | 31.88 | 2,876 | 3.81× |
| Gas station grid | 286.46 | 34.04 | 2,141 | 8.41× |
| Event latency grid | 194.79 | 23.04 | 2,797 | 8.45× |
| Process communication | 71.08 | 13.00 | 2,269 | 5.47× |
| Machine shop grid | 247.69 | 44.40 | 2,264 | 5.58× |
| Movie renege | 449.46 | 41.81 | 2,117 | 10.75× |
| Parcel grid | 207.27 | 41.71 | 2,109 | 4.97× |
| 100 clock trials in one call | 648.10 | 233.21 | 2,571 | 2.78× |
| 1,000 customers | 6,649.21 | 802.38 | 3,359 | 8.29× |

The SimPy timer includes creating environments and collecting observations.
The worker timer includes Python communication and JSON decoding. A fresh
executable also pays for process startup. All timings exclude building the
plans, compilation and input generation. The runner additionally records
the fresh executable's internal timer as `rust_us`.

The six-tick clock run is faster in SimPy. One call for 100 trials spreads
the communication cost across the batch and brings the worker cost to
2.33 µs per trial.

A separate comparison alternated saved builds from before and after the
compiler and worker changes. Over 31 pairs, the 1,000-customer median fell
from 17.07 ms to 0.99 ms through Python (17.2×). The executable's internal
timer fell from 16.64 ms to 0.63 ms over 17 runs (26.2×). The gas station
grid fell from 88.7 to 44.4 µs through Python over 501 pairs (2.0×).
The old and new executables emitted byte-identical JSON on all six paired
workloads, which included a 400-trial gas station run in place of the
batched clock case.

The models demonstrate selected SimPy behaviors. The helpers support
one-shot waits over nonempty event groups, named request and release
events, and explicit cancellation. They do not interpret Python process
generators, propagate SimPy exceptions or model every Store subtype.
