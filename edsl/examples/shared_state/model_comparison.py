"""Run the same validation workflow for aggregate and individual outcomes."""

from dataclasses import replace
from pathlib import Path

from edsl.sharedstate import (
    CalibrationPlan,
    CrossValidation,
    ObservedMoment,
    View,
    choose,
    field,
)
from .moment_estimation import service_times


def service_simulation():
    """Record a separate long-visit indicator for out-of-sample checks."""
    # Each candidate forecasts the risk of a long visit. Neither uses the
    # long-visit indicator to estimate parameters.
    sim = service_times(batch=256).simulation
    server = sim.machine("server")
    server = replace(
        server, view={**server.view, "late": choose(field("duration") > 4.0, 1.0, 0.0)}
    )
    return replace(
        sim,
        machines={"server": server},
        record={**sim.record, "late": View("server", "late")},
    )


def service_comparison():
    """Compare fixing and estimating the duration range. Keep days intact."""
    sim = service_simulation()
    mean = ObservedMoment("time", "duration")
    second = ObservedMoment("square", "duration", statistic="second_moment")
    fixed = CalibrationPlan(
        sim,
        parameters={"setup": (0.0, 4.0)},
        moments=(mean,),
        checks=("late",),
    )
    flexible = replace(
        fixed,
        parameters={**fixed.parameters, "width": (0.1, 6.0)},
        moments=(mean, second),
    )
    return CrossValidation(
        {"Fixed range": fixed, "Estimated range": flexible},
        key="visit",
        folds=3,
        block_by="day",
        score="late",
        seed=42,
    )


def service_records():
    """Small synthetic sample with three visits per day."""
    records = []
    for i in range(60):
        duration = 2.0 + 3.0 * ((i * 19) % 59) / 58.0
        records.append(
            dict(visit=i, day=i // 3, duration=duration, late=int(duration > 4.0))
        )
    return records


def travel_comparison():
    """Compare the existing travel plan against training shares on every fold."""
    from .travel_calibration import calibration_plan, MODES

    return CrossValidation(
        {"Travel": calibration_plan()},
        key="person",
        folds=3,
        choices=MODES,
        group_by="party",
        seed=42,
    )


def main():
    from .travel_calibration import travelers

    root = Path("artifacts/calibration")
    root.mkdir(parents=True, exist_ok=True)
    for name, study, data in [
        ("service", service_comparison(), service_records()),
        ("travel", travel_comparison(), travelers(root / "TravelMode.csv")),
    ]:
        (root / f"{name}_cv_plan.json").write_text(study.to_json())
        result = study.run(data)
        (root / f"{name}_cv.json").write_text(result.to_json())
        print(
            result.report(
                root / f"{name}_cv.html", title=f"{name.title()} model validation"
            )
        )


if __name__ == "__main__":
    main()
