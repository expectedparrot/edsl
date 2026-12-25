# Discrete-event simulation with EventCalendar

Use this pattern when simulated time jumps to the next arrival, completion
or deadline. A SimPy process resumes at a `yield`. In EDSL, give that
continuation an event kind and store the data it needs in machine fields
or the event value. The resulting plan can be saved as JSON. Translating a
generator requires choosing the state and commands explicitly.

## A single-server queue

Run the following in a fresh directory. Three customers arrive at times
0, 1 and 1. One server takes either one or two time units per customer.
Service is FIFO and nobody leaves early, so the time the server next
becomes free is enough to reserve each customer's place.

```python
from pathlib import Path
from edsl.sharedstate import (
    Call, Event, EventCalendar, Machine, Param, Simulation, StateType as T,
    View, append, arg, assign, choose, field, state_field, when,
)

c = EventCalendar([Event(0, "arrive", 0), Event(1, "arrive", 1), Event(1, "arrive", 2)])
arrives = c.kind == "arrive"
free = field("free_at")
start = choose(free > c.now, free, c.now)
finish = start + arg("service")
dispatch = c.command(
    inputs={"service": T.number(minimum=0)},
    effects=[
        when(arrives, assign("free_at", finish)),
        when(arrives, append("waits", start - c.now)),
        when(c.kind == "leave", append("departures", c.value)),
    ],
    schedule=[c.after(finish - c.now, "leave", c.value, when=arrives)],
)
server = Machine(
    name="Server",
    constants=c.constants,
    fields={
        **c.fields,
        "free_at": state_field(T.number(minimum=0), 0.0),
        "waits": state_field(T.sequence(), []),
        "departures": state_field(T.sequence(), []),
    },
    commands={"dispatch": dispatch},
    view={"done": c.finished(), "waits": field("waits"), "order": field("departures")},
)
plan = Simulation(
    {"server": server},
    [Call("server", "dispatch", {"service": Param("service")})],
    max_rounds=6,
    parameters={"service": 1.0},
    until=View("server", "done"),
    history=False,
).grid(service=[1.0, 2.0])

saved = plan.to_json()
rows = Simulation.from_json(saved).run().rows["runs"]
assert [r["server.waits"] for r in rows] == [[0, 0, 1], [0, 1, 3]]
assert all(r["server.order"] == [0, 1, 2] for r in rows)
assert all(r["stop_reason"] == "until" and r["rejections"] == 0 for r in rows)
Path("queue.json").write_text(saved, encoding="utf-8")
```

Each dispatch reads the same pre-command snapshot for its effects and
successors. The example computes `finish` once as an expression and reuses
it. Reading `free_at` again would still give the old reservation time.

## Check the translation

- `Event(at, kind, value, priority=1)` takes an absolute time. Use
  `c.after(delay, kind, value, when=...)` for a relative delay. Smaller
  priority numbers run first, then insertion order breaks ties.
- Read `c.now`, `c.kind` and `c.value` during dispatch. Report `c.last_time`
  after a transition. `c.finished(until=t)` excludes events at time t.
- Bound the number of events, including zero-delay callbacks. An active
  negative dynamic delay leaves the event pending. Check `stop_reason`
  as well as rejections to catch stalled runs.
- For patience or cancellation, track the waiting list and resource
  reservations explicitly. A stale deadline must leave a served customer
  alone. Test the case where a release and a deadline coincide.
- For parity with SimPy, fix the arrivals and durations in both engines.
  Compare event timestamps, customer IDs and final resource state.

Validate and run the saved design with `ep state plan queue.json` and
`ep state run-plan queue.json --backend python -o tables.json`. Check the
JSON envelopes for `status` and `warnings`. For the compiled path, read
`ep skills show edsl-shared-state-rust --reference references/typed-plans.md`.
