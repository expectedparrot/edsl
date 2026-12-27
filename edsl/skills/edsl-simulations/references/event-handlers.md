# Combine resources, storage and event waits

Two parcels arrive together. Only one fits in the buffer. Readers collect
them at times 1 and 2, then share one packing station. Dispatch waits for
a packed parcel and a signature, or a cutoff at time 5.

```python
from edsl.sharedstate import (
    AllOf, AnyOf, Call, Event, EventCalendar, EventCondition, Machine,
    Resource, Simulation, StateType, Store, View, append, field, state_field, when,
)

c = EventCalendar([
    Event(0, "put", 11), Event(0, "put", 12),
    Event(1, "get", 0), Event(2, "get", 1),
    Event(3, "signed", 1), Event(5, "cutoff", -1),
])
box = Store(c, "box", capacity=1)
desk = Resource(c, "desk", capacity=1)
gate = EventCondition(c, "gate", AnyOf(AllOf("packed", "signed"), "cutoff"))
dispatch = c.command(
    effects=[
        when(box.accepted, append("admitted", c.now)),
        when(desk.granted, append("starts", c.now)),
        when(gate.fired, append("dispatches", dict(time=c.now, events=gate.events))),
    ],
    schedule=[
        box.handle(put="put", get="get"),
        c.after(0, "request", box.item, when=box.received),
        desk.handle(request="request", release="packed"),
        c.after(2, "packed", c.value, when=desk.granted),
        gate.handle(),
    ],
)
logs = ("admitted", "starts", "dispatches")
machine = Machine(
    name="Packing",
    constants=c.constants,
    fields={
        **c.fields, **box.fields, **desk.fields, **gate.fields,
        **{k: state_field(StateType.sequence(), []) for k in logs},
    },
    commands={"dispatch": dispatch},
    view={"done": c.finished(), **{k: field(k) for k in logs}},
)
plan = Simulation(
    {"line": machine}, [Call("line", "dispatch")], max_rounds=40,
    until=View("line", "done"), history=False,
)
row = plan.run().rows["runs"][0]
assert row["line.admitted"] == [0, 1]
assert row["line.starts"] == [1, 3]
assert row["line.dispatches"] == [{"time": 3, "events": ["packed", "signed"]}]
```

Each helper expands into ordinary machine fields, effects and timeouts.
Give each a unique name, merge its fields once and include its handler
once per dispatch. Reserve names such as `box.received` and `gate.ready`
for the generated callbacks. All actions read the pre-command snapshot.

| Helper | Inputs and observations |
|---|---|
| `Resource` | Use a unique request ID as the event value. `users` and `waiting` list active and queued IDs. A release returns a slot. A cancellation withdraws a pending request. |
| `Store` | A put carries an item. A get carries a reader ID. On `received`, `c.value` identifies the reader and `box.item` is the delivered item. Read `items`, `put_queue` and `get_queue` to check for unfinished work. |
| `EventCondition` | Each leaf captures the first matching event. On `fired`, `events` lists matched labels in declaration order and `values` maps them to payloads. The result then freezes. |

Pass `priority=` to the resource handler for lower-number-first service.
Ties are FIFO. With `preemptive=True` on the resource, a higher-priority
request can displace a user. On `desk.preempted`, pause that user's work
and explicitly request service again if needed. A preemption does not
cancel a separate timeout. Use an interruptible timer to invalidate it.
Use `cancel=` on the handler to name a waiting-request cancellation event.

A full store blocks further puts, and an empty store blocks reads.
Optional `cancel_put=` and `cancel_get=` event kinds withdraw matching
queued values. Use unique IDs for independent cancellation. A drained
calendar can still have blocked callers, so check the queues before
declaring a run successful.

An event condition watches from the beginning of a run and fires once.
Each nonempty `AnyOf` or `AllOf` group schedules its own zero-delay
notification. Results include all matching leaves processed before the
outer notification, even a partial match in another branch. To distinguish
two occurrences of one event kind, supply predicates such as
`matches={"first": (c.kind == "packed") & (c.value == 11)}` and use
`"first"` as a leaf. The wait leaves other work scheduled. In a plan's
`until` clause, `AnyOf` and `AllOf` still combine current view conditions.

## Verify a new design

- Start with one small input. Record event times, IDs, queue contents and
  blocked requests. Compare each observation after a JSON round trip.
- Include simultaneous arrivals and a timeout tied with a grant. For a
  bounded store, try both an early put into a full buffer and an early get
  from an empty one. Test cancellation while blocked.
- For typed Rust, keep event payloads uniform. IDs into constant tables can
  carry jobs with different attributes through the same calendar. Pass
  positive integer capacities directly or use `arg("slots")` with a
  `StateType.integer(minimum=1)` command input and a `Param` binding.
- Follow `ep skills show edsl-shared-state-rust --reference references/typed-plans.md`
  to verify compiled execution. In a source checkout, the parcel example
  in `examples/simpy_models/parcels.py` compares two buffer capacities and
  two worker counts against SimPy.
