"""Simulation plan semantics, analytical checks and standalone Rust parity."""

from dataclasses import replace
import json
from math import sqrt
import os
import subprocess

from click.testing import CliRunner
import pytest

from edsl.__main__ import app
from edsl.dataset import Dataset
from edsl.examples.shared_state.simulation_plans import epidemic, market, opinions
from edsl.examples.shared_state.schelling import schelling, neighbors
from edsl.sharedstate import (
    AllOf,
    AnyOf,
    Call,
    Command,
    Complete,
    Each,
    Lookup,
    Machine,
    Member,
    Parallel,
    Param,
    Population,
    Repeat,
    Schedule,
    Simulation,
    SimulationResults,
    StateType,
    View,
    Views,
    When,
    arg,
    assign,
    current_value,
    field,
    require,
    state_field,
)


def counter():
    return Machine(
        name="Counter",
        constants={},
        fields={"x": state_field(StateType.integer(), 0)},
        commands={
            "add": Command(
                {"amount": StateType.integer()},
                (
                    assign("x", field("x") + arg("amount")),
                    require(arg("amount") >= 0, code="negative"),
                ),
            ),
        },
        view={
            "x": field("x"),
            "positive": field("x") > 0,
            "index": current_value("index", 0),
        },
        complete_when=field("x") >= 3,
    )


def switches():
    a, b = View("a", "x"), View("b", "x")
    return Simulation(
        machines={"a": counter(), "b": counter()},
        setup=[Call("a", "add", {"amount": 1})],
        schedule=Schedule(
            [
                When(
                    View("a", "positive"),
                    [
                        Parallel(
                            [
                                Call("a", "add", {"amount": b}),
                                Call("b", "add", {"amount": a}),
                            ]
                        ),
                    ],
                ),
                Repeat(2, [Call("a", "add", {"amount": -1})]),
            ]
        ),
        until=AnyOf(AllOf(Complete("a"), Complete("b")), Complete("b")),
        record={"a": a, "b": b, "both": AllOf(Complete("a"), Complete("b"))},
        max_rounds=10,
        trace=True,
    )


def test_parallel_conditions_rejections():
    plan = switches()
    result = plan.run()
    rows = result.rows["rounds"]
    assert [(r["a"], r["b"]) for r in rows] == [(1, 0), (1, 1), (2, 2), (4, 4)]
    assert rows[-1]["both"] is True
    assert rows[-1]["rejections"] == 6
    assert len(result.events) == 13
    assert [
        r["reason_code"] for r in result.rows["events"] if r["status"] == "rejected"
    ] == ["negative"] * 6
    initial = plan.run(until=View("a", "positive"))
    assert len(initial.rounds) == len(initial.events) == 1
    assert initial.rows["runs"][0]["round"] == 0
    assert initial.rows["runs"][0]["stop_reason"] == "until"


def test_step_replay_takes_one_snapshot_per_parallel_group():
    plan = switches()
    result = plan.run()
    frames = plan.replay_steps(result)
    assert len(frames) == 10
    assert [e for f in frames for e in f["events"]] == result.rows["events"]
    assert frames[0]["round"] == 0 and frames[0]["states"]["b"][0]["x"] == 0
    assert len(frames[1]["events"]) == 2
    assert frames[1]["states"] == {"a": [{"x": 1}], "b": [{"x": 1}]}
    assert frames[2]["events"][0]["status"] == "rejected"
    assert frames[2]["states"] == frames[1]["states"]
    frames[2]["states"]["a"][0]["x"] = 99
    assert frames[1]["states"]["a"][0]["x"] == 1


def test_same_plan_different_information_sets():
    simultaneous = opinions().run(max_rounds=1, trace=True)
    sequential = opinions("sequential").run(max_rounds=1, trace=True)
    assert simultaneous.rows["runs"][0]["mean"] == 0.5
    assert sequential.rows["runs"][0]["mean"] != 0.5
    for result, first in [(simultaneous, 0.0), (sequential, 0.25)]:
        second = [e for e in result.rows["events"] if e["command"] == "listen"][1]
        assert second["inputs"]["opinions"][0] == first
    assert isinstance(simultaneous.runs, Dataset)
    members = simultaneous.members("opinions")
    assert len(members) == 8
    assert members.to_dicts()[0]["member_index"] == 0
    assert len(simultaneous.members("opinions", table="runs")) == 4
    with pytest.raises(ValueError, match="aligned"):
        simultaneous.members("mean")


def test_cartesian_design_and_analytic_equilibrium():
    base = market()
    plan = base.grid(productivity=[0.5, 1.0, 2.0], endowment=[1.0, 2.0, 3.0])
    result = plan.run(history=False)
    assert plan.run_count == len(result.runs) == 9
    assert base.run_count == 1
    assert not result.rounds and not result.events
    assert (
        len(
            {
                (r["param.productivity"], r["param.endowment"])
                for r in result.rows["runs"]
            }
        )
        == 9
    )
    for r in result.rows["runs"]:
        A, T = r["param.productivity"], r["param.endowment"]
        assert r["stop_reason"] == "until"
        assert r["wage"] == pytest.approx(A * sqrt(3 / (4 * T)), abs=2e-7)
        assert r["hours"] == pytest.approx(T / 3, abs=2e-7)
        assert abs(r["labor_gap"]) < 1e-7 and abs(r["goods_gap"]) < 1e-7


def test_seeded_replicates_and_initial_conditions():
    plan = epidemic().grid(chance=[0, 50, 100])
    results = plan.run(repetitions=4, seed=13)
    assert len(results.runs) == 12
    assert [r["seed"] for r in results.rows["runs"]] == [13, 14, 15, 16] * 3
    for r in results.rows["runs"]:
        assert r["stop_reason"] == "until" and r["active"] == 0
        if r["param.chance"] == 0:
            assert r["recovered"] == 1
        if r["param.chance"] == 100:
            assert r["recovered"] == 12 and r["round"] == 7
    for r in results.rows["rounds"]:
        assert 0 <= r["active"] + r["recovered"] <= 12
        if not r["round"]:
            assert (r["active"], r["recovered"]) == (1, 0)
    assert results.rows == plan.run(repetitions=4, seed=13).rows
    assert len({r["recovered"] for r in results.rows["runs"][4:8]}) > 1


def test_stop_cap_and_overrides():
    result = opinions().run(grid={"weight": [0.0, 0.5, 1.0]})
    assert [(r["round"], r["stop_reason"]) for r in result.rows["runs"]] == [
        (40, "max_rounds"),
        (10, "until"),
        (1, "until"),
    ]
    assert json.loads(result.to_json()) == result.to_dict()
    assert SimulationResults.from_json(result.to_json()).rows == result.rows


def test_population_by_count_and_index():
    p = Simulation(
        {"p": Population(counter(), n=3)},
        [Each("p", "add", {"amount": 1})],
        until=Complete("p"),
        max_rounds=4,
        record={"last": View("p", "x", index=2), "indices": Views("p", "index")},
    )
    row = p.run().rows["runs"][0]
    assert row["round"] == row["last"] == 3 and row["indices"] == [0, 1, 2]


@pytest.mark.parametrize(
    "change,match",
    [
        ({"max_rounds": 0}, "max_rounds"),
        ({"repetitions": False}, "repetitions"),
        ({"seed": -1}, "seed"),
        ({"record": {"round": View("a", "x")}}, "Reserved"),
        ({"until": Complete("absent")}, "Unknown machine"),
        ({"record": {"v": View("a", "private")}}, "Unknown view"),
        ({"schedule": [Each("a", "add", {"amount": 1})]}, "Each"),
        ({"schedule": [Call("a", "add", {"amount": Member("x")})]}, "member attribute"),
        (
            {"schedule": [Call("a", "add", {"amount": Param("missing")})]},
            "Missing parameter",
        ),
        ({"schedule": [Call("a", "add", {})]}, "Invalid command"),
        ({"schedule": [Parallel([Call("a", "add", {"amount": 0})] * 2)]}, "distinct"),
        ({"axes": {"bogus": [1, 2]}}, "Unused"),
        ({"axes": {"bogus": []}}, "nonempty"),
    ],
)
def test_early_validation(change, match):
    with pytest.raises(ValueError, match=match):
        replace(switches(), **change)


def test_serialized_plan_validation():
    with pytest.raises(ValueError, match="Boolean"):
        switches().run(until=View("a", "x"))
    with pytest.raises(ValueError, match="member index"):
        opinions().run(record={"x": View("people", "opinion")})
    with pytest.raises(ValueError, match="invalid|Invalid"):
        Simulation.from_dict(
            {
                **switches().to_dict(),
                "schedule": [
                    {"op": "call", "target": "a", "command": "invalid", "inputs": {}}
                ],
            }
        )
    with pytest.raises(ValueError, match="format"):
        Simulation.from_dict({**switches().to_dict(), "version": 2})
    with pytest.raises(ValueError, match="round 1"):
        opinions().run(grid={"weight": [1.5]})


def cases():
    return [
        switches(),
        schelling(side=5, vacancies=3).grid(threshold=[0.0, 0.4]),
        market().grid(productivity=[1.0, 2.0], endowment=[1.0, 3.0]),
        opinions().grid(weight=[0.0, 0.5, 1.0]),
        replace(opinions("random"), trace=True, seed=7, repetitions=2),
        replace(epidemic().grid(chance=[0, 50, 100]), trace=True, repetitions=2),
    ]


@pytest.mark.parametrize("plan", cases())
def test_round_trip_and_source(plan, tmp_path):
    restored = Simulation.from_json(plan.to_json())
    assert restored.to_dict() == plan.to_dict()
    assert restored.run().rows == plan.run().rows
    project = restored.compile().write(tmp_path / "project")
    assert "fn advance" in (project / "src/plan.rs").read_text()
    assert (project / "src/machines.rs").is_file()
    with pytest.raises(ValueError, match="native"):
        plan.compile().build(tmp_path / "server", target="server")


def cli(*args, code=0):
    out = CliRunner().invoke(app, ["state", *map(str, args)])
    assert out.exit_code == code, out.output
    envelope = json.loads(out.output)
    if code:
        assert envelope["status"] == "error"
        return envelope["error"]
    assert envelope["status"] == "ok" and not envelope["warnings"]
    return envelope["data"]


def test_cli_plan_and_run(tmp_path):
    path, result = tmp_path / "plan.json", tmp_path / "result.json"
    receipt = cli(
        "plan",
        "--example",
        "opinions",
        "--grid",
        '{"weight":[0,1]}',
        "--repetitions",
        2,
        "--no-history",
        "-o",
        path,
    )
    assert receipt["runs"] == 4
    assert cli("plan", path)["runs"] == 4
    assert cli("run-plan", path, "-o", result)["rounds"] == 0
    expected = Simulation.from_json(path.read_text()).run().rows
    assert json.loads(result.read_text()) == expected
    assert cli("run-plan", path, "-o", result, code=1)["code"] == "SIMULATION_ERROR"
    assert (
        cli("plan", path, "--grid", '{"typo":[1]}', code=5)["code"]
        == "VALIDATION_ERROR"
    )
    cli("compile", path, "--target", "rust", "-o", tmp_path / "src")


@pytest.mark.skipif(os.getenv("EDSL_TEST_RUST") != "1", reason="Optional native builds")
@pytest.mark.parametrize("plan", cases())
def test_compiled_execution(plan, tmp_path):
    expected = plan.run().rows
    compiled = plan.compile()
    binary = compiled.build(tmp_path / "simulation")
    assert json.loads(subprocess.check_output([binary])) == expected
    assert compiled.run().rows == expected


def test_schelling_grid_and_moves():
    plan = schelling(side=8, vacancies=6, seed=42)
    assert neighbors(0, 8) == [1, 8, 9] and len(neighbors(10, 8)) == 8
    assert plan.run(grid={"threshold": [0.0]}).rows["runs"][0]["round"] == 0
    results = plan.run().rows
    rows = results["rounds"]
    assert rows[-1]["unhappy"] == 0
    assert len(rows) > 1
    before = None
    for row in rows:
        ids = row["residents"]
        assert len(set(ids) - {""}) == 58
        assert sorted(ids) == sorted(rows[0]["residents"])
        if before is not None:
            destinations = {p: i for i, p in enumerate(ids) if p}
            movers = [
                (p, i)
                for i, p in enumerate(before["residents"])
                if p and destinations[p] != i
            ]
            assert len(movers) == min(6, before["unhappy"])
            for p, i in movers:
                assert not before["residents"][destinations[p]]
                groups = [
                    before["residents"][j][0]
                    for j in neighbors(i, 8)
                    if before["residents"][j]
                ]
                assert groups.count(p[0]) < len(groups) * row["param.threshold"]
        before = row
    plan.machines["sites"].members[0]["neighbors"] = [64]
    with pytest.raises(ValueError, match="Gather"):
        plan.validate()


def test_schelling_default_personas_and_plan():
    board = schelling()
    members = board.machines["sites"].members
    assert len(members) == 2500
    assert sum(m["resident"]["group"] == "A" for m in members) == 1125
    assert sum(m["resident"]["group"] == "B" for m in members) == 1125
    assert Simulation.from_json(board.to_json()).to_dict() == board.to_dict()


def test_residents_decide_independently_without_a_board():
    plan = schelling(side=4, vacancies=2)
    resident = plan.machine("residents")
    assert "threshold" not in plan.machine("sites").fields
    assert "threshold" not in resident.view
    assert set(resident.commands["decide"].inputs) == {"neighbors"}
    for threshold, expected in [(0.4, False), (0.5, True)]:
        person = resident.session()
        person.execute("initialize", {"id": "A1", "group": "A", "threshold": threshold})
        person.execute("decide", {"neighbors": ["A", "B", "A", "B", "B", ""]})
        assert person.render_view()["move"] is expected
        person.execute("decide", {"neighbors": ["", ""]})
        assert person.render_view()["move"] is False


def test_requests_follow_residents_across_moves():
    plan = schelling(side=5, vacancies=3)
    people = plan.machines["residents"].members
    # Give each person a persistent preference, with no changes to site logic.
    for i, person in enumerate(people):
        person["threshold"] = i % 2
    start, *rest = plan.setup
    start = replace(start, inputs={**start.inputs, "threshold": Member("threshold")})
    plan = replace(
        plan,
        setup=[start, *rest],
        parameters={},
        max_rounds=5,
        record={
            **plan.record,
            "requests": Views("residents", "move"),
            "relayed": Views("sites", "requested"),
        },
    )
    rows = Simulation.from_json(plan.to_json()).run().rows["rounds"]
    assert len(rows) > 2
    assert rows[0]["residents"] != rows[1]["residents"]
    for row in rows:
        board = row["residents"]
        for p, request in zip(people, row["requests"]):
            cell = board.index(p["id"])
            groups = [board[j][0] for j in neighbors(cell, 5) if board[j]]
            assert request == (groups.count(p["group"]) < len(groups) * p["threshold"])
            assert row["relayed"][cell] == request
        assert not any(v for name, v in zip(board, row["relayed"]) if not name)


def test_lookup_validates_keys_and_snapshot():
    plan = schelling(side=4, vacancies=2)
    step = next(s for s in plan.schedule if s.command == "decide")
    with pytest.raises(ValueError, match="simultaneous"):
        replace(plan, schedule=[replace(step, mode="sequential")])
    with pytest.raises(ValueError, match="public views"):
        replace(
            plan,
            schedule=[
                replace(
                    step,
                    inputs={
                        "neighbors": Lookup(
                            "sites", "neighbors", by="occupant", match="threshold"
                        )
                    },
                )
            ],
        )
    people = plan.machines["residents"].members
    people[0]["id"] = "missing"
    with pytest.raises(ValueError, match="matching text key"):
        plan.run()
    people[0]["id"] = people[1]["id"]
    with pytest.raises(ValueError, match="unique text keys"):
        plan.run()
