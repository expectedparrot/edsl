"""Discrete event ordering, queue behavior, serialization and Rust parity."""

import json
import os
import subprocess
from dataclasses import replace

import pytest

from edsl.sharedstate import (
    Call,
    Command,
    Event,
    EventCalendar,
    InterruptibleTimer,
    Machine,
    Simulation,
    StateType as T,
    View,
    append,
    arg,
    assign,
    field,
    reduce,
    state_field,
    when,
)
from examples.simpy_models import (
    Job,
    TicketRequest,
    bank_jobs,
    bank_renege,
    breakdowns,
    carwash,
    carwash_jobs,
    clocks,
    fuel_requests,
    gas_station,
    machine_shop,
    message_pipe,
    movie_renege,
    service_queue,
)


def checked(plan, *, general=False):
    restored = Simulation.from_json(plan.to_json())
    assert restored.to_dict() == plan.to_dict()
    expected = restored.run().rows
    assert all(row["rejections"] == 0 for row in expected["runs"])
    compiled = restored.compile(optimize=True)
    assert compiled.is_typed
    if os.getenv("EDSL_TEST_RUST") == "1":
        if general:
            assert restored.run(backend="rust").rows == expected
        output = subprocess.check_output(
            [compiled.build(), "--require-typed", "--workers", "1"]
        )
        assert json.loads(output) == expected
    return expected["runs"]


def test_clocks_and_exclusive_horizon():
    (row,) = checked(replace(clocks(), history=True), general=True)
    assert [(e["time"], e["clock"]) for e in row["ticks"]] == [
        (0, "fast"),
        (0, "slow"),
        (0.5, "fast"),
        (1, "slow"),
        (1, "fast"),
        (1.5, "fast"),
    ]
    assert row["round"] == 6 and row["stop_reason"] == "until"
    assert clocks(until=0).run().rows["runs"][0]["round"] == 0
    assert clocks().run(max_rounds=3).rows["runs"][0]["stop_reason"] == "max_rounds"


def test_dynamic_ties_and_priority():
    c = EventCalendar([Event(4, "normal"), Event(1, "source"), Event(4, "peer")])
    start = c.kind == "source"
    dispatch = c.command(
        [append("log", c.kind)],
        schedule=[
            c.after(3, "new", when=start),
            c.after(3, "urgent", priority=0, when=start),
            c.after(0, "immediate", when=start),
        ],
    )
    machine = Machine(
        "Tie",
        c.constants,
        {**c.fields, "log": state_field(T.sequence(), [])},
        {"dispatch": dispatch},
        {"log": field("log"), "done": c.finished()},
    )
    plan = Simulation(
        {"m": machine}, [Call("m", "dispatch")], 6, until=View("m", "done")
    )
    (row,) = checked(plan, general=True)
    assert row["m.log"] == ["source", "immediate", "urgent", "normal", "peer", "new"]
    assert row["stop_reason"] == "until"


@pytest.mark.parametrize("sorted_initial", [True, False])
def test_queue_snapshot_and_initial_order(sorted_initial):
    c = EventCalendar(
        [Event(1, "first"), Event(3, "a"), Event(3, "b"), Event(5, "last")],
        name="pending",
    )
    rows = c.constants[c.name]
    if not sorted_initial:
        rows[0], rows[1] = rows[1], rows[0]
    dispatch = c.command(
        schedule=[
            c.after(2, "c"),
            c.after(2, "skip", when=False),
            c.after(2, "d"),
            c.after(2, "urgent", priority=0),
        ]
    )
    machine = Machine(
        "Pending",
        c.constants,
        c.fields,
        {"dispatch": dispatch},
        {"queue": c.pending, "second": c.pending.at(1)},
    )
    plan = Simulation({"m": machine}, [Call("m", "dispatch")], 1, history=True)
    code = plan.compile(optimize=True)._project.plan_code
    assert ("impl QueueOrder for" in code) == sorted_initial
    (row,) = checked(plan)
    expected = (
        ["urgent", "a", "b", "c", "d", "last"]
        if sorted_initial
        else ["first", "b", "urgent", "last", "c", "d"]
    )
    assert [entry["kind"] for entry in row["m.queue"]] == expected
    assert row["m.second"]["kind"] == expected[1]


@pytest.mark.parametrize("reset", [False, True])
def test_sorted_task_list_requires_order_preserving_writes(reset):
    # A plain Machine with a text sort key, independent of EventCalendar.
    tasks = field("tasks")
    rows = [dict(label="a", id=1), dict(label="b", id=2), dict(label="b", id=3)]
    updated = reduce(
        "sort_records", tasks.drop_first() + [dict(label="b", id=4)], fields=["label"]
    )
    commands = {"next_task": Command({}, [assign("tasks", updated)])}
    schedule = []
    if reset:
        commands["reset"] = Command({}, [assign("tasks", rows[::-1])])
        schedule.append(Call("m", "reset"))
    schedule.append(Call("m", "next_task"))
    machine = Machine(
        "Tasks",
        {},
        {"tasks": state_field(T.sequence(T.map()), rows)},
        commands,
        {"tasks": tasks},
    )
    plan = Simulation({"m": machine}, schedule, 1)
    code = plan.compile(optimize=True)._project.plan_code
    assert ("impl QueueOrder for" in code) == (not reset)
    (row,) = checked(plan)
    assert [task["id"] for task in row["m.tasks"]] == (
        [1, 2, 4] if reset else [2, 3, 4]
    )


@pytest.mark.parametrize("bad", [-1, True, float("inf"), float("nan"), "yesterday"])
def test_invalid_times(bad):
    with pytest.raises(ValueError):
        Event(bad, "arrival")
    with pytest.raises(ValueError):
        EventCalendar.after(bad, "departure")


def test_invalid_dynamic_timeout_keeps_snapshot_and_falls_back():
    c = EventCalendar([Event(1, "go")])
    cmd = c.command(
        [append("log", c.kind)],
        inputs={"delay": T.integer()},
        schedule=[c.after(arg("delay"), "next")],
    )
    machine = Machine(
        "Delay",
        c.constants,
        {**c.fields, "log": state_field(T.sequence(), [])},
        {"tick": cmd},
        {"log": field("log"), "time": c.last_time},
    )
    plan = Simulation({"m": machine}, [Call("m", "tick", {"delay": -1})], 1)
    rows = plan.run().rows
    assert rows["runs"][0]["m.log"] == [] and rows["runs"][0]["m.time"] == 0
    if os.getenv("EDSL_TEST_RUST") == "1":
        compiled = plan.compile(optimize=True)
        assert compiled.is_typed
        assert compiled.run().rows == rows


def test_resource_grid_and_customer_timeouts():
    plan = service_queue([Job(0, 4), Job(1, 1, 3), Job(2, 2, 5), Job(3, 1, 0.5)]).grid(
        capacity=[1, 2, 4]
    )
    single, double, many = checked(plan, general=True)
    assert single["abandoned"] == [dict(job=3, time=3.5), dict(job=1, time=4.0)]
    assert [x["job"] for x in single["starts"]] == [0, 2]
    assert single["finishes"][-1] == dict(job=2, time=6.0)
    assert many["abandoned"] == []
    assert all(r["busy"] == 0 and not r["waiting"] for r in [single, double, many])


@pytest.mark.parametrize("builder", [bank_renege, carwash, gas_station])
def test_resource_models(builder):
    (row,) = checked(builder())
    assert row["stop_reason"] == "until"
    if builder is carwash:
        assert len(row["finishes"]) == 6 and row["busy"] == 1
        assert [e["time"] for e in row["starts"]] == [0, 0, 5, 5, 10, 10, 16]
    elif builder is gas_station:
        assert row["orders"] == [460]
        assert row["deliveries"] == [dict(time=760, liters=188)]
        assert row["fuel"] == 93 and len(row["finishes"]) == 8
    else:
        assert [r["job"] for r in row["abandoned"]] == [1, 3, 4]


def test_release_and_deadline_callbacks_share_a_timestamp():
    jobs = [Job(0, 2), Job(0, 2), Job(1, 2, 4), Job(2, 1, 0), Job(2, 1)]
    (row,) = checked(service_queue(jobs, capacity=2))
    assert row["abandoned"] == [dict(time=2, job=3)]
    assert [e["job"] for e in row["starts"]] == [0, 1, 2, 4]
    assert row["busy"] == 0 and row["waiting"] == []


def test_simpy_reference():
    pytest.importorskip("simpy")
    from examples.simpy_models import reference

    assert clocks().run().rows["runs"][0]["ticks"] == reference.clocks()["ticks"]
    for capacity in (1, 2, 3, 4):
        for jobs, horizon in (
            (carwash_jobs(), 20),
            ([Job(0, 2), Job(0, 2), Job(1, 2, 4), Job(2, 1, 0), Job(2, 1)], None),
            ([Job(0, 1, 3), Job(0, 1)], None),
            (bank_jobs(), None),
            ([Job(0, 4), Job(1, 1, 3), Job(2, 2, 5), Job(3, 1, 0.5)], None),
            ([Job(0, 5), Job(0, 2), Job(0, 3)], 1),
        ):
            row = (
                service_queue(jobs, capacity=capacity, until=horizon)
                .run()
                .rows["runs"][0]
            )
            expected = reference.service_queue(jobs, capacity=capacity, until=horizon)
            assert {k: row[k] for k in expected} == expected
        row = gas_station(capacity=capacity).run().rows["runs"][0]
        expected = reference.gas_station(fuel_requests(), capacity=capacity)
        assert {k: row[k] for k in expected} == expected


def test_interrupt_resume_replace_and_stop():
    # A second timer is replaced with one expiring at exactly the same time.
    # A marker scheduled between those timeouts must precede the completion.
    # This detects stale callbacks even if stop() suppresses the second one.
    c = EventCalendar(
        [
            Event(at, kind, InterruptibleTimer.payload(key))
            for at, kind, key in [
                (0, "start", "a"),
                (0, "start", "b"),
                (0, "start", "c"),
                (2, "replace", "b"),
                (3, "pause", "a"),
                (4, "pause", "a"),
                (4, "stop", "c"),
                (5, "resume", "a"),
                (6, "resume", "a"),
                (6, "resume", "c"),
            ]
        ]
    )
    t = InterruptibleTimer(c, "finish")
    dispatch = c.command(
        [
            when(
                t.fired | (c.kind == "mark"), append("log", dict(key=t.key, time=c.now))
            ),
            when(c.kind == "resume", append("left", t.remaining(t.key))),
        ],
        schedule=[
            t.start(t.key, 10, when=c.kind == "start"),
            c.after(8, "mark", t.payload("marker"), when=c.kind == "replace"),
            t.start(t.key, 8, when=c.kind == "replace"),
            t.pause(t.key, when=c.kind == "pause"),
            t.resume(t.key, when=c.kind == "resume"),
            t.stop(t.key, when=(c.kind == "stop") | t.fired),
        ],
    )
    machine = Machine(
        "Timers",
        c.constants,
        {
            **c.fields,
            **t.fields,
            "log": state_field(T.sequence(), []),
            "left": state_field(T.sequence(), []),
        },
        {"dispatch": dispatch},
        {"log": field("log"), "left": field("left"), "done": c.finished()},
    )
    plan = Simulation(
        {"m": machine}, [Call("m", "dispatch")], 20, until=View("m", "done")
    )
    (row,) = checked(plan, general=True)
    assert row["m.left"] == [7, 6, 0]
    assert row["m.log"] == [
        dict(key="marker", time=10),
        dict(key="b", time=10),
        dict(key="a", time=12),
    ]
    assert row["stop_reason"] == "until"


def test_timer_action_validation():
    c = EventCalendar([Event(0, "start")])
    t = InterruptibleTimer(c, "finish")
    with pytest.raises(ValueError, match="another calendar"):
        EventCalendar([]).command(schedule=[t.start("a", 1)])
    with pytest.raises(ValueError):
        t.start("a", -1)
    with pytest.raises(TypeError):
        t.pause("a", when=1)
    with pytest.raises(TypeError):
        t.stop(1)


def test_preemptive_workshop():
    (row,) = checked(machine_shop(), general=True)
    assert row["interruptions"] == [3, 15, 23, 43]
    assert [e["time"] for e in row["fixed"]] == [7, 11, 19, 27, 31, 47]
    assert [e["time"] for e in row["completed"] if e["worker"] == "upkeep"] == [36, 56]
    assert not row["repairs"]


def _requests():
    return [
        TicketRequest(at, movie, n)
        for at, movie, n in [
            (0, "A", 2),
            (0.1, "A", 4),
            (0.2, "A", 3),
            (0.3, "B", 2),
            (0.4, "A", 1),
            (0.5, "A", 1),
            (4, "A", 1),
        ]
    ]


def test_sellout_broadcast_preserves_other_customers():
    (row,) = checked(movie_renege(_requests(), tickets=5), general=True)
    assert row["sold_out"] == [dict(time=1.5, movie="A")]
    assert row["reneged"] == [dict(time=1.5, customer=i) for i in (4, 5)]
    assert row["attempts"][-1] == dict(time=2.5, customer=3, success=True)
    assert row["stock"] == {"A": 0, "B": 3}


def test_latency_and_independent_inboxes():
    (row,) = checked(
        message_pipe([0, 0, 1, 3], service=(0, 2), latency=1, until=4), general=True
    )
    assert [m["time"] for m in row["received_0"]] == [1, 1, 2]
    assert [m["time"] for m in row["received_1"]] == [1, 3]
    assert row["inbox_0"] == [] and row["inbox_1"] == [2]


def test_simpy_interrupts_signals_and_stores():
    pytest.importorskip("simpy")
    from examples.simpy_models import reference

    def compare(plan, expected):
        (row,) = plan.run().rows["runs"]
        assert row["stop_reason"] == "until"
        assert {k: row[k] for k in expected} == expected

    for failures in (breakdowns(), [(10, 0), (10, 1), (10, 0), (14, 0)], []):
        compare(machine_shop(failures), reference.machine_shop(failures))
    compare(
        movie_renege(_requests(), tickets=5),
        reference.movie_renege(_requests(), tickets=5),
    )
    for delay in (0, 1, 4):
        opts = dict(service=(0, 2), latency=delay, until=4)
        times = [0, 0, 1, 3]
        compare(message_pipe(times, **opts), reference.message_pipe(times, **opts))
