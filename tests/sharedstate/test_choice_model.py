"""Discrete choice estimation, transport, live alternatives and process decisions."""

import json
import math
import os
import subprocess

import pytest

from edsl.examples.shared_state.hiring_choice import (
    FEATURES,
    OUTSIDE,
    applicant,
    hiring_plan,
    synthetic_history,
)
from edsl.sharedstate import (
    ChoiceModel,
    Command,
    Machine,
    MultinomialLogit,
    Process,
    Resource,
    Runtime,
    Simulation,
    StateType as T,
    arg,
    assign,
    field,
    local,
    map_sequence,
    state_field,
)

NATIVE = os.getenv("EDSL_TEST_RUST") == "1"
POOL = [{"id": "a", "x": 1}, {"id": "b", "x": 0}]


def test_probabilities_serialization_and_no_hire():
    m = MultinomialLogit({"x": math.log(2)}, outside_option={"utility": 0})
    assert m.probabilities(POOL) == pytest.approx(
        {"a": 0.5, "b": 0.25, "outside": 0.25}
    )
    assert m.probabilities([]) == {"outside": 1.0}
    assert m.sample([], seed=0) == "outside"
    for load in (ChoiceModel.from_json, MultinomialLogit.from_json):
        restored = load(m.to_json())
        assert restored.to_dict() == m.to_dict()
        assert restored.probabilities(POOL) == m.probabilities(POOL)
    spec = m.to_dict()
    spec["coefficients"]["x"] = 7
    spec["outside_option"]["id"] = "something_else"
    assert m.outside_option["id"] == "outside" and m.coefficients["x"] == math.log(2)
    for patch in ({"type": "unknown"}, {"version": True}, {"path": "file"}):
        with pytest.raises(ValueError):
            ChoiceModel.from_dict({**spec, **patch})


def test_numerical_stability_and_portable_draws():
    m = MultinomialLogit({"x": 1}, id_column="worker")
    pool = [dict(worker="X", x=10001), dict(worker="Y", x=10000)]
    assert m.probabilities(pool)["X"] == pytest.approx(1 / (1 + math.exp(-1)))
    runtime = Runtime()
    results = set()
    for i in range(15):
        pick = m.sample(pool, seed=i, key="employer")
        assert pick == runtime.evaluate(m.choose(pool, seed=i, key="employer"), {})
        results.add(pick)
    assert results == {"X", "Y"}


@pytest.mark.parametrize(
    "options",
    [{}, {"x": True}, {"x": float("nan")}, {"x": float("inf")}, {"id": 1}, {"": 0}],
)
def test_bad_coefficients(options):
    with pytest.raises(ValueError):
        MultinomialLogit(options)


@pytest.mark.parametrize(
    "pool",
    [
        [{"id": "a"}],
        [{"id": "a", "x": True}],
        [POOL[0], POOL[0]],
        [{"id": "outside", "x": 0}],
        [{"x": 1}],
        [{"id": "a", "x": math.nan}],
    ],
)
def test_invalid_sets(pool):
    m = MultinomialLogit({"x": 2}, outside_option={"utility": 0})
    with pytest.raises(ValueError):
        m.probabilities(pool)
    with pytest.raises(ValueError):
        m.choose(pool)


def test_fit_known_likelihood_and_unequal_choice_sets():
    # On the same binary menu, three A choices per B imply beta=log(3).
    fit = MultinomialLogit.fit([POOL] * 4, ["a", "a", "a", "b"], features=["x"])
    assert fit.coefficients["x"] == pytest.approx(math.log(3))
    # Only one inside option and an outside utility of 2. Empty menus are
    # allowed and contribute zero log likelihood.
    fit = MultinomialLogit.fit(
        [POOL[:1]] * 4 + [[]],
        ["a", "a", "a", "no", "no"],
        features=["x"],
        outside_option={"id": "no", "utility": 2},
    )
    assert fit.coefficients["x"] == pytest.approx(2 + math.log(3))
    assert fit.probabilities(POOL[:1])["a"] == pytest.approx(0.75)


def test_fit_respects_feature_units():
    pool = [{"id": "a", "x": 1e10}, {"id": "b", "x": 0}]
    fit = MultinomialLogit.fit([pool] * 4, ["a", "a", "a", "b"], features=["x"])
    assert fit.probabilities(pool)["a"] == pytest.approx(0.75)


def test_nested_draws_use_enclosing_key():
    m = MultinomialLogit({"x": 0.25})
    keys = ["a", "b", "c"]
    nested = map_sequence(
        keys, item="weights", value_expr=m.choose(POOL, seed=4, key=local("weights"))
    )
    assert Runtime().evaluate(nested, {}) == [
        m.sample(POOL, seed=4, key=k) for k in keys
    ]
    assert Runtime().evaluate(m.choose(POOL, seed=4), {}) == m.sample(POOL, seed=4)


def test_fit_checks_identification_and_separation():
    fit = MultinomialLogit.fit
    with pytest.raises(ValueError, match="unavailable"):
        fit([POOL], ["absent"], features=["x"])
    with pytest.raises(ValueError):
        fit([POOL], [], features=["x"])
    with pytest.raises(ValueError, match="identified"):
        fit([POOL[:1]], ["a"], features=["x"])
    with pytest.raises(ValueError, match="separation"):
        fit([POOL], ["a"], features=["x"])
    shrunk = fit([POOL], ["a"], features=["x"], l2=1)
    b = shrunk.coefficients["x"]
    assert b == pytest.approx(1 / (1 + math.exp(b)))


def test_live_machine_input():
    m = MultinomialLogit({"x": 1}, outside_option=OUTSIDE)
    select = m.choose(arg("available"), seed=3, key="review")
    options = T.sequence(T.record({"id": T.text(), "x": T.number()}))
    machine = Machine(
        "Employer",
        {},
        {"worker": state_field(T.text(), "")},
        {"decide": Command({"available": options}, (assign("worker", select),))},
        {"worker": field("worker")},
    )
    restored = Machine.from_json(machine.to_json())
    for backend in ["python", "rust"] if NATIVE else ["python"]:
        with restored.session(backend=backend) as session:
            for pool in [POOL, [], [dict(id="only", x=1000)]]:
                session.execute("decide", {"available": pool})
                assert session.render_view()["worker"] == m.sample(
                    pool, seed=3, key="review"
                )


def checked(plan):
    p = Simulation.from_json(plan.to_json())
    assert p.to_dict() == plan.to_dict()
    rows = p.run().rows
    assert all(r["rejections"] == 0 for r in rows["runs"])
    compiled = p.compile(optimize=True)
    assert compiled.is_typed
    if NATIVE:
        assert p.run(backend="rust").rows == rows
        assert (
            json.loads(
                subprocess.check_output(
                    [compiled.build(), "--require-typed", "--workers", "2"]
                )
            )
            == rows
        )
    return rows["runs"]


def test_fitted_process_and_compiled_frequencies():
    m = MultinomialLogit.fit(
        *synthetic_history(), features=FEATURES, outside_option=OUTSIDE
    )
    assert m.coefficients == pytest.approx(
        dict(hire=2, hourly_rate=-0.08, rating_above_four=1.25), abs=0.1
    )
    pool = [applicant("A", 30, 4.6), applicant("B", 30, 4.6)]
    rows = checked(hiring_plan(m, pool, repetitions=10))
    for row in rows:
        (decision,) = row["selected_worker"]
        assert decision == dict(
            process="employers",
            job=0,
            time=48,
            choice=m.sample(
                pool, seed=row["seed"], key="choose.employers.selected_worker:0"
            ),
        )
    if NATIVE:
        rows = (
            hiring_plan(m, pool, repetitions=5000)
            .run(backend="rust", optimize=True)
            .rows["runs"]
        )
        for name, p in m.probabilities(pool).items():
            count = sum(r["selected_worker"][0]["choice"] == name for r in rows)
            assert count / len(rows) == pytest.approx(p, abs=0.025)


def test_waiting_changes_who_decides_but_preserves_paired_draws():
    m = MultinomialLogit({"x": 1}, outside_option=OUTSIDE)
    proc = (
        Process("reviewer")
        .request("desk", timeout=1)
        .wait(2)
        .choose("pool", model=m, save_as="worker")
        .release("desk")
        .finish()
    )
    plan = (
        Simulation(
            processes={"team": proc},
            resources={"desk": Resource()},
            population=[{"pool": POOL}, {"pool": []}],
        )
        .grid(desks=[1, 2])
        .replicate(3)
    )
    rows = checked(plan)
    for one, two in zip(rows[:3], rows[3:]):
        assert one["abandoned"][0]["job"] == 1
        assert one["worker"] == two["worker"][:1]
        assert two["worker"][1] == dict(process="team", job=1, time=2, choice="no_hire")


def test_process_validation_and_empty_sets():
    def build(m, name="worker", repeat=False):
        emp = Process("boss").choose("pool", model=m, save_as=name)
        if repeat:
            emp = emp.choose("pool", model=m, save_as=name)
        return Simulation(processes={"team": emp.finish()}, population=[dict(pool=[])])

    with pytest.raises(ValueError, match="empty"):
        build(MultinomialLogit({"x": 1}))
    m = MultinomialLogit({"x": 1}, outside_option=OUTSIDE)
    with pytest.raises(ValueError, match="Reserved"):
        build(m, "completed")
    with pytest.raises(ValueError, match="Repeated"):
        build(m, repeat=True)
    assert checked(build(m))[0]["worker"][0]["choice"] == "no_hire"
