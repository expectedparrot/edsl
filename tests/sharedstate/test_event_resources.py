"""Calendar resources use the ordinary interpreter and typed plan compiler."""

import pytest

from edsl.sharedstate import (
    AllOf,
    AnyOf,
    Event,
    EventCalendar,
    EventCondition,
    Resource,
    Store,
    StateType as T,
    append,
    constant,
    field,
    state_field,
    when,
)
from examples.simpy_models import parcel_line
from examples.simpy_models._plan import _plan
from tests.sharedstate.test_event_calendar import checked


def run_component(component, action, signals, views, *, constants=None):
    log = field("log")
    plan = _plan(
        "Events",
        component.calendar,
        [when(predicate, append("log", entry)) for predicate, entry in signals],
        [action],
        fields={**component.fields, "log": state_field(T.sequence(), [])},
        views={"log": log, **views},
        constants=constants,
        max_events=60,
    )
    (row,) = checked(plan, general=True)
    assert row["stop_reason"] == "until"
    return row


def test_priority_cancellation_and_fifo():
    c = EventCalendar(
        [
            Event(t, k, i)
            for t, k, i in [
                (0, "arrive", 0),
                (1, "arrive", 1),
                (2, "arrive", 2),
                (2, "arrive", 3),
                (3, "arrive", 4),
                (4, "cancel", 4),
                (5, "leave", 0),
                (6, "leave", 2),
            ]
        ]
    )
    desk = Resource(c, "desk")
    row = run_component(
        desk,
        desk.handle(
            request="arrive",
            release="leave",
            cancel="cancel",
            priority=constant("priorities").at(c.value),
        ),
        [(desk.granted, c.value)],
        dict(users=desk.users, waiting=desk.waiting),
        constants={"priorities": [0, 2, 1, 1, 0]},
    )
    assert row["log"] == [0, 2, 3]
    assert row["users"] == [3] and row["waiting"] == [1]


def test_preemption_selects_lowest_priority_then_latest_arrival():
    c = EventCalendar([Event(t, "arrive", i) for i, t in enumerate((0, 0, 1, 2, 3))])
    desk = Resource(c, "desk", capacity=2, preemptive=True)
    row = run_component(
        desk,
        desk.handle(
            request="arrive",
            release="leave",
            priority=constant("priorities").at(c.value),
        ),
        [
            (desk.granted, dict(kind="start", id=c.value)),
            (desk.preempted, dict(kind="stop", id=c.value)),
        ],
        dict(users=desk.users, waiting=desk.waiting),
        constants={"priorities": [2, 2, 1, 1, 0]},
    )
    assert row["users"] == [2, 4]
    assert row["waiting"] == []
    assert [r["id"] for r in row["log"] if r["kind"] == "stop"] == [0, 1, 3]


def test_grant_displaced_before_the_callback():
    c = EventCalendar([Event(0, "arrive", 1), Event(0, "arrive", 0)])
    desk = Resource(c, "desk", preemptive=True)
    row = run_component(
        desk,
        desk.handle(request="arrive", release="leave", priority=c.value),
        [
            (desk.granted, dict(kind="start", id=c.value)),
            (desk.preempted, dict(kind="stop", id=c.value)),
        ],
        dict(users=desk.users),
    )
    assert row["log"] == [dict(kind="stop", id=1), dict(kind="start", id=0)]


def test_bounded_store_waiting_readers_and_writers():
    c = EventCalendar(
        [
            Event(t, k, i)
            for t, k, i in [
                (0, "read", 7),
                (0, "read", 8),
                (2, "put", 3),
                (2, "put", 4),
                (2, "put", 5),
                (2, "put", 6),
                (3, "read", 9),
                (4, "put", 10),
            ]
        ]
    )
    box = Store(c, "inbox", capacity=1)
    row = run_component(
        box,
        box.handle(put="put", get="read"),
        [(box.received, dict(reader=c.value, item=box.item, time=c.now))],
        dict(items=box.items, puts=box.put_queue, gets=box.get_queue),
    )
    assert row["log"] == [
        dict(reader=7, item=3, time=2),
        dict(reader=8, item=4, time=2),
        dict(reader=9, item=5, time=3),
    ]
    assert row["items"] == [6] and row["puts"] == [10] and not row["gets"]


def test_cancel_blocked_store_operations():
    c = EventCalendar(
        [
            Event(0, "put", 1),
            Event(0, "put", 2),
            Event(1, "drop", 2),
            Event(2, "get", 7),
            Event(2, "get", 8),
            Event(3, "quit", 8),
            Event(4, "put", 3),
        ]
    )
    box = Store(c, "box")
    row = run_component(
        box,
        box.handle(put="put", get="get", cancel_put="drop", cancel_get="quit"),
        [(box.received, box.item)],
        dict(items=box.items, puts=box.put_queue, gets=box.get_queue),
    )
    assert row["log"] == [1] and row["items"] == [3]
    assert not row["puts"] and not row["gets"]


def test_anyof_includes_same_time_results_and_freezes_first_values():
    c = EventCalendar(
        [Event(0, "b", 2), Event(0, "a", 1), Event(0, "a", 11), Event(1, "c", 3)]
    )
    wait = EventCondition(c, "wait", AnyOf("a", "b", "c"))
    row = run_component(
        wait, wait.handle(), [(wait.fired, wait.events)], dict(values=wait.values)
    )
    assert row["log"] == [["a", "b"]]
    assert row["values"] == {"a": 1, "b": 2}


def test_nested_wait_cutoff_and_partial_results():
    rows = checked(parcel_line().grid(servers=[1, 2], slots=[1, 2]), general=True)
    for row in rows:
        assert not any(
            row[k] for k in ("users", "waiting", "contents", "pending", "readers")
        )
        if row["param.servers"] == 1:
            assert row["dispatches"] == [dict(time=8, events=["first", "deadline"])]
            assert row["signals"] == dict(first=0, deadline=-1)
        else:
            assert row["dispatches"] == [dict(time=6, events=["first", "second"])]


def test_parcel_line_matches_simpy():
    pytest.importorskip("simpy")
    from examples.simpy_models import reference

    for deadline in (1, 6, 8, 15):
        for servers in (1, 2):
            opts = dict(slots=1, servers=servers, deadline=deadline)
            row = parcel_line(**opts).run().rows["runs"][0]
            expected = reference.parcel_line(**opts)
            assert {k: row[k] for k in expected} == expected


def test_invalid_components():
    c = EventCalendar([Event(0, "begin")])
    for cls in (Resource, Store):
        for cap in (True, 0, -1, 2.5):
            with pytest.raises(ValueError):
                cls(c, "unit", capacity=cap)
    with pytest.raises(ValueError):
        Store(c, "box").handle(put="send", get="send")
    with pytest.raises(ValueError):
        Resource(c, "rack").handle(request="rack.granted", release="release")
    for condition in (AnyOf(), AllOf("one", 3), AnyOf("gate.ready")):
        with pytest.raises(ValueError):
            EventCondition(c, "gate", condition)
