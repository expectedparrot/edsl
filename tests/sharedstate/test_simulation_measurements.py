"""Recording derived columns must leave existing trial semantics intact."""

from dataclasses import replace
import json
import os
import subprocess

import pytest

from edsl.examples.shared_state.simulation_plans import opinions
from edsl.sharedstate import Simulation, current_value, field, reduce
from examples.simpy_models.process_bank import experiment


def checked(base, **measurements):
    assert "measurements" not in base.to_dict()
    plan = base.measure(**measurements)
    restored = Simulation.from_json(plan.to_json())
    assert restored.to_dict() == plan.to_dict()
    assert set(restored.outputs()) == set(base.outputs()) | measurements.keys()
    assert restored.to_dict()["schedule"] == base.to_dict()["schedule"]
    expected = restored.run().rows
    saved = base.run()
    original = saved.rows
    unchanged = saved.to_json()
    assert saved.measure(**measurements).rows == expected
    assert saved.to_json() == unchanged
    for key in ("runs", "rounds"):
        assert [
            {k: v for k, v in r.items() if k not in measurements} for r in expected[key]
        ] == original[key]
    assert expected["events"] == original["events"]
    compiled = restored.compile(optimize=True)
    assert compiled.names == tuple(base.machines)
    assert compiled.is_typed
    if os.getenv("EDSL_TEST_RUST") == "1":
        # Python 3.12 compensates floating sums. Allow only the last few
        # bits of the derived sum to vary, keeping every original column exact.
        def check_native(rows):
            for table in ("runs", "rounds"):
                for native, reference in zip(rows[table], expected[table], strict=True):
                    if "total" in reference:
                        assert native["total"] == pytest.approx(
                            reference["total"], abs=1e-15
                        )
                        native["total"] = reference["total"]
            assert rows == expected

        check_native(restored.run(backend="rust").rows)
        native = subprocess.check_output(
            [compiled.build(), "--workers", "2", "--require-typed"]
        )
        check_native(json.loads(native))
    return expected


def test_measure_random_schedule_from_round_zero():
    rows = checked(
        opinions("random").replicate(3),
        size=field("opinions").length(),
        total=reduce("sum", field("opinions")),
        elapsed=current_value("round"),
        seed_text=current_value("seed"),
    )
    assert rows["rounds"][0]["elapsed"] == 0
    for row in rows["rounds"] + rows["runs"]:
        assert row["size"] == 4 and row["total"] == sum(row["opinions"])
        assert row["elapsed"] == row["round"]
        assert row["seed_text"] == str(row["seed"])


def test_process_measurements_leave_service_draws_intact():
    rows = checked(
        experiment().replicate(2),
        served=field("completed").length(),
        left=field("abandoned").length(),
    )
    assert not rows["rounds"]
    for row in rows["runs"]:
        assert row["served"] + row["left"] == 12
        assert row["left"] == len(row["abandoned"])


def test_offline_default_views_bind_only_exact_saved_names():
    saved = replace(opinions(), record={}).run()
    size = field("people.opinion").length()
    for name in ("param.weight", "run_id", "people", "people.missing", "_view0"):
        with pytest.raises(ValueError):
            saved.measure(value=field(name))

    # A derived column may share a machine name or an internal field name.
    measured = saved.measure(people=size, _view0=field("observer.mean"))
    again = measured.measure(
        total=field("people") + size,
        difference=field("_view0") - field("observer.mean"),
    )
    assert size.to_dict() == field("people.opinion").length().to_dict()
    for row in again.rows["runs"] + again.rows["rounds"]:
        assert row["total"] == 8
        assert row["difference"] == 0


def test_only_explicit_recorded_columns_and_trial_context_are_visible():
    base = opinions()
    with pytest.raises(ValueError, match="explicit record"):
        replace(base, record={}).measure(size=field("opinions").length())
    for expressions in (
        {"mean": field("spread")},
        {"round": field("mean")},
        {"private": field("no_such_field")},
        {"index": current_value("index")},
        {"constant": 1},
    ):
        with pytest.raises(ValueError):
            base.measure(**expressions)
    measured = base.measure(size=field("opinions").length())
    with pytest.raises(ValueError, match="Duplicate"):
        measured.measure(size=field("spread"))
    with pytest.raises(ValueError):
        measured.measure(double=field("size") * 2)


def test_compiled_numeric_summaries():
    rows = checked(
        opinions(),
        average=reduce("mean", field("opinions")),
        count_yes=reduce("sum", [True, False, False, False]),
        share_yes=reduce("mean", [True, False, False, False]),
        middle=reduce("median", field("opinions")),
        int_average=reduce("mean", [1, 2, 3, 4]),
        odd=reduce("median", [1.0, 9.0, 2.0]),
    )
    for row in rows["rounds"]:
        assert row["average"] == row["middle"] == 0.5
        assert row["odd"] == 2 and row["int_average"] == 2.5
        assert row["count_yes"] == 1 and row["share_yes"] == 0.25


def test_wide_records_compile_with_measurements():
    base = opinions()
    record = {f"value{i}": base.record["mean"] for i in range(80)}
    rows = checked(
        replace(base, record=record, max_rounds=2),
        combined=field("value0") + field("value79"),
    )
    assert all(r["combined"] == 1.0 for r in rows["rounds"])
