"""Process syntax is an authoring layer over ordinary simulation plans."""

import json
import os
import subprocess
from dataclasses import replace

import pytest

from edsl.sharedstate import Process, Resource, Simulation
from examples.simpy_models import Job, bank_jobs
from examples.simpy_models.process_bank import bank, experiment


def checked(plan):
    encoded = plan.to_json()
    restored = Simulation.from_json(encoded)
    assert restored.to_dict() == plan.to_dict()
    assert not {"processes", "resources", "population"}.intersection(
        json.loads(encoded)
    )
    expected = restored.run().rows
    assert all(r["rejections"] == 0 for r in expected["runs"])
    compiled = restored.compile(optimize=True)
    assert compiled.is_typed
    if os.getenv("EDSL_TEST_RUST") == "1":
        assert restored.run(backend="rust").rows == expected
        native = subprocess.check_output(
            [compiled.build(), "--workers", "2", "--require-typed"]
        )
        assert json.loads(native) == expected
    return expected["runs"]


def customers(jobs):
    return [
        dict(arrival_time=j.arrival, service_duration=j.service, patience=j.patience)
        for j in jobs
    ]


def test_grid_and_terminal_outcomes():
    jobs = [Job(0, 4), Job(1, 1, 3), Job(2, 2, 5), Job(3, 1, 0.5)]
    plan = bank(customers(jobs)).grid(tellers=[1, 2])
    assert plan.run_count == 2 and not plan.history
    one, two = checked(plan)
    assert [(x["time"], x["job"], x["outcome"]) for x in one["abandoned"]] == [
        (3.5, 3, "leave"),
        (4, 1, "leave"),
    ]
    assert [x["job"] for x in one["completed"]] == [0, 2]
    assert [x["job"] for x in two["completed"]] == [1, 0, 2]
    assert [(x["time"], x["job"]) for x in two["abandoned"]] == [(3.5, 3)]
    assert all(
        not row["teller_users"] and not row["teller_waiting"] for row in (one, two)
    )


def test_resource_reentry_isolated_from_first_deadline():
    visitor = (
        Process("visitor")
        .request("desk", timeout=2)
        .wait(1)
        .release("desk")
        .request("desk", timeout=9)
        .wait(1)
        .release("desk")
        .finish()
    )
    other = (
        Process("other")
        .wait_until(0.5)
        .request("desk")
        .wait(4)
        .release("desk")
        .finish()
    )
    plan = Simulation(
        processes={"visitors": visitor, "others": other},
        population={"visitors": [{}], "others": [{}]},
        resources={"desk": Resource()},
    )
    (row,) = checked(plan)
    assert [(r["process"], r["time"]) for r in row["starts"]] == [
        ("visitors", 0),
        ("others", 1),
        ("visitors", 5),
    ]
    assert not row["abandoned"]
    assert [r["time"] for r in row["completed"]] == [5, 6]


def test_priority_two_stages_and_horizon():
    process = (
        Process("parcel")
        .request("scan", priority="rank")
        .wait(2)
        .release("scan")
        .request("pack")
        .wait(3)
        .release("pack")
        .finish()
    )
    plan = Simulation(
        processes={"parcels": process},
        population=[{"rank": r} for r in (0, 2, 1)],
        resources={
            "scan": Resource(capacity=1, parameter="scanners"),
            "pack": Resource(),
        },
        until=6,
    ).grid(scanners=[1])
    (row,) = checked(plan)
    assert [r["job"] for r in row["starts"] if r["resource"] == "scan"] == [0, 2, 1]
    assert [r["job"] for r in row["completed"]] == [0]
    assert row["scan_users"] == [dict(process="parcels", job=1)]
    assert row["pack_users"] == [dict(process="parcels", job=2)]


def test_wait_only_and_immutable_steps():
    base = Process("clock").wait(3)
    slow = base.wait_until(6).wait(1).finish()
    fast = base.wait_until(1).finish()
    plan = Simulation(
        processes={"fast": fast, "slow": slow}, population={"fast": [{}], "slow": [{}]}
    )
    (row,) = checked(plan)
    assert [(e["process"], e["time"]) for e in row["completed"]] == [
        ("fast", 3),
        ("slow", 7),
    ]
    assert plan.run(history=True).rows["rounds"]
    assert plan.run(max_rounds=1).rows["runs"][0]["stop_reason"] == "max_rounds"


def test_paired_stochastic_durations():
    base = bank([dict(arrival_time=0, patience=100)] * 3, service=Process.randint(1, 6))
    plan = replace(base, seed=10).grid(tellers=[1, 2]).replicate(3)
    assert base.run_count == 1 and plan.run_count == 6
    rows = checked(plan)

    def durations(row):
        starts = {e["job"]: e["time"] for e in row["starts"]}
        return {e["job"]: e["time"] - starts[e["job"]] for e in row["completed"]}

    assert [r["seed"] for r in rows] == [10, 11, 12] * 2
    assert list(map(durations, rows[:3])) == list(map(durations, rows[3:]))
    assert durations(rows[0]) != durations(rows[1])


@pytest.mark.parametrize(
    "jobs,until",
    [
        (bank_jobs(), 480),
        ([Job(0, 1, 0), Job(0, 2, 1), Job(1, 2, 0), Job(2, 3)], 20),
        ([Job(0, 4), Job(1, 1, 3), Job(2, 2, 5), Job(3, 1, 0.5)], 4),
    ],
)
def test_matches_simpy(jobs, until):
    pytest.importorskip("simpy")
    rows = bank(customers(jobs), until=until).grid(tellers=[1, 2, 3]).run().rows["runs"]
    for row in rows:
        assert_matches_simpy(row, jobs, until)


def assert_matches_simpy(row, jobs, until):
    from examples.simpy_models import reference

    ref = reference.service_queue(jobs, capacity=row["param.tellers"], until=until)
    for label in ("arrivals", "starts", "finishes", "abandoned"):
        events = row["completed" if label == "finishes" else label]
        assert [dict(job=e["job"], time=e["time"]) for e in events] == ref[label]
    assert [e["job"] for e in row["teller_waiting"]] == ref["waiting"]
    assert len(row["teller_users"]) == ref["busy"]


@pytest.mark.skipif(os.getenv("EDSL_TEST_RUST") != "1", reason="Rust integration")
def test_paired_experiment_against_simpy():
    pytest.importorskip("simpy")
    # Give each customer a private teller in a fifth cell to observe all
    # service demands without duplicating the compiler's random number logic.
    plan = experiment().grid(tellers=[12, 1, 2, 3, 4])
    rows = plan.run(backend="rust", optimize=True).rows["runs"]
    assert len(rows) == 5000
    demands = {}
    for row in rows:
        assert not row["rejections"] and row["stop_reason"] == "until"
        if row["param.tellers"] == 12:
            finishes = {e["job"]: e["time"] for e in row["completed"]}
            demands[row["seed"]] = [Job(i, finishes[i] - i, 3) for i in range(12)]
    assert len(demands) == 1000
    for row in rows:
        assert_matches_simpy(row, demands[row["seed"]], 480)


@pytest.mark.parametrize(
    "process,message",
    [
        (Process("a").wait(1), "finish"),
        (Process("a").wait("unknown").finish(), "column"),
        (Process("a").wait(-1).finish(), "time"),
        (Process("a").request("missing").finish(), "Undeclared"),
        (Process("a").request("desk").finish(), "Unreleased"),
        (Process("a").release("desk").finish(), "matching"),
        (Process("a").request("desk").request("desk").finish(), "Already holding"),
    ],
)
def test_invalid_processes(process, message):
    with pytest.raises(ValueError, match=message):
        Simulation(
            processes={"a": process}, population=[{}], resources={"desk": Resource()}
        )


def test_invalid_builders():
    with pytest.raises(ValueError, match="timed"):
        Process("a").request("desk").on_timeout("leave")
    with pytest.raises(ValueError, match="after finish"):
        Process("a").finish().wait(1)
    with pytest.raises(ValueError):
        Process.randint(5, 2)
    with pytest.raises(ValueError, match="repetitions"):
        Simulation(processes={"a": Process("a").finish()}, population=[{}]).replicate(0)
