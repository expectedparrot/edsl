# Declarative processes

A customer arrives, waits for a teller and either leaves when their patience
runs out or finishes service. Describe that sequence once with `Process`.
Each record in the population supplies one customer's times. A number in
a time argument is a literal and a string names a column.

```python
from edsl.sharedstate import Process, Resource, Simulation

customers = [
    {"arrival_time": i, "patience": 3, "service_duration": 4}
    for i in range(4)
]


def bank(service):
    customer = (
        Process("customer")
        .wait_until("arrival_time")              # absolute time
        .request("teller", timeout="patience")   # time allowed in the queue
        .on_timeout("leave")                     # terminal outcome
        .wait(service)                           # time holding the slot
        .release("teller")
        .finish()
    )
    return Simulation(
        processes={"customers": customer},
        resources={"teller": Resource(capacity=2)},
        population=customers,
        until=480,
    )


plan = bank("service_duration")
saved = plan.to_json()
restored = Simulation.from_json(saved)
rows = restored.grid(tellers=[1, 2]).run().rows["runs"]
assert [len(r["completed"]) for r in rows] == [2, 4]
```

With one teller, the customer who arrives at minute 1 reaches their
deadline at minute 4. The first service ends at the same time. The
deadline resolves before the next grant reaches that customer, so they
leave. Inspect `rows[0]["abandoned"]` for the time and outcome of each exit.

Each builder method returns a new definition. Constructing the simulation
expands these steps into an event calendar, resource queues and a table
of instructions inside a regular machine. Each request has its own ID so
a late timeout cannot cancel the same customer's next visit. The saved
plan contains data and runs without the Python builder or a SimPy runtime.

### Running paired experiments

For variable service times, pass `Process.randint(1, 6)` to `bank` to sample
whole minutes from 1 through 6. The draw depends on the trial seed and the
position of the step in the expanded population. Keep the population and
steps in the same order to give each customer the same service demand
across staffing levels, even if the order of service changes. Fixed
durations give identical outcomes on every replication.

```python
from edsl.sharedstate import field

sampled = bank(Process.randint(1, 6))
measured = sampled.measure(
    served=field("completed").length(), left=field("abandoned").length()
)
design = measured.grid(tellers=[1, 2, 3, 4]).replicate(1000)
results = design.run(backend="rust", optimize=True)
assert len(results.rows["runs"]) == 4000
assert all(r["served"] + r["left"] == len(customers) for r in results.rows["runs"])
```

The capacity parameter defaults to the resource name plus `s`. Use
`Resource(capacity=2, parameter="staff")` to choose `.grid(staff=[1, 2])`.
Replications use consecutive seeds starting at the plan seed for each
grid cell. Use `optimize=True` on trusted plans with the Rust toolchain
installed. The example in `examples/simpy_models/process_bank.py`
uses 12 customers and writes the plan, trial rows and staffing summary.

Already have saved runs? Use [offline measurement and paired comparisons](paired-experiments.md)
to count departures by seed without rerunning the queue. In this example each
customer either completes service or leaves, so the two counts are dependent.

### Reading the event logs

- Identify a member by `process` (the population key) and `job` (the
  zero-based row number within that group). For several definitions, pass
  a dictionary of populations keyed exactly like `processes`.
- `arrivals` records each member's first scheduled action. `completed`
  records successful finishes. Resource plans also record `requests`,
  `starts`, `releases` and `abandoned`. A lower integer `priority` in
  `request()` goes first among waiters. Equal priorities preserve FIFO order.
- The horizon excludes events at `until`. Check `teller_users` and
  `teller_waiting` for unfinished work. A pending deadline can advance
  `last_time` after service ends. Use the completion log for finish times.
  Process plans omit per-event snapshots unless you set `history=True`.

Use this syntax for finite sequences ending in `finish()`. Pair every
request with a release. A timeout ends that member's sequence, so release
other resources before a timed request. For loops, preemption or custom
recovery after a timeout, use explicit event handlers.
