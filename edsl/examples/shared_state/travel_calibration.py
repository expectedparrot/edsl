"""Calibrate travel choices on the public AER TravelMode data, then score unseen travelers."""

import csv
import hashlib
import json
from pathlib import Path
from urllib.request import urlopen

from edsl.sharedstate import (
    CalibrationPlan,
    Command,
    Each,
    Machine,
    Member,
    Param,
    Population,
    Simulation,
    StateType as T,
    Views,
    arg,
    assign,
    exp,
    field,
    local,
    logsumexp,
    let,
    state_field,
)

SOURCE = "https://vincentarelbundock.github.io/Rdatasets/csv/AER/TravelMode.csv"
DIGEST = "19eba878f6f0c7f2318f6724e83f6eb0de73a43aeecb586fab39d53963507657"
MODES = ("air", "train", "bus", "car")
ATTRIBUTES = ("gcost", "wait", "travel")


def travelers(path):
    """Pivot four alternatives per traveler into one record before splitting."""
    path = Path(path)
    if path.exists():
        data = path.read_bytes()
    else:
        with urlopen(SOURCE, timeout=30) as response:
            data = response.read()
    if hashlib.sha256(data).hexdigest() != DIGEST:
        raise ValueError(
            "Unexpected TravelMode.csv contents. Check the source and version."
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_bytes(data)
    by_id = {}
    for r in csv.DictReader(data.decode().splitlines()):
        by_id.setdefault(r["individual"], {})[r["mode"]] = r
    records = []
    for key, options in by_id.items():
        (selected,) = [k for k in MODES if options[k]["choice"] == "yes"]
        records.append(
            dict(
                person=key,
                party="Solo" if options["car"]["size"] == "1" else "Group",
                **{k: [float(options[m][k]) for m in MODES] for k in ATTRIBUTES},
                **{k + "_chosen": float(options[selected][k]) for k in ATTRIBUTES},
                **{m + "_chosen": float(m == selected) for m in MODES}
            )
        )
    return records


def travel_model():
    """Conditional logit with driving as the reference option."""
    params = dict(
        air_bias=1.0, train_bias=0.0, bus_bias=0.0, cost_effect=-1.0, wait_effect=-2.0
    )
    utilities = []
    for j, mode in enumerate(MODES):
        u = (
            arg("gcost").at(j) * arg("cost_effect") / 100.0
            + arg("wait").at(j) * arg("wait_effect") / 100.0
        )
        utilities.append(u if mode == "car" else u + arg(mode + "_bias"))
    vector = T.sequence(T.number())
    scores = field("scores")

    def probability(j):
        return exp(scores.at(j) - local("denom"))

    def normalized(x):
        return let("denom", logsumexp(scores), x)

    outputs = {k: normalized(probability(j)) for j, k in enumerate(MODES)}
    for k in ATTRIBUTES:
        value = probability(0) * field(k).at(0)
        for j in range(1, 4):
            value = value + probability(j) * field(k).at(j)
        outputs[k] = normalized(value)
    person = Machine(
        "Traveler",
        {},
        {k: state_field(vector, [0.0] * 4) for k in ("scores", *ATTRIBUTES)},
        {
            "choose": Command(
                {**{k: T.number() for k in params}, **{k: vector for k in ATTRIBUTES}},
                (assign("scores", utilities), *(assign(k, arg(k)) for k in ATTRIBUTES)),
            )
        },
        outputs,
    )
    return Simulation(
        {"people": Population(person, members=[{k: [0.0] * 4 for k in ATTRIBUTES}])},
        [
            Each(
                "people",
                "choose",
                {**{k: Param(k) for k in params}, **{k: Member(k) for k in ATTRIBUTES}},
            )
        ],
        parameters=params,
        max_rounds=1,
        history=False,
        record={k: Views("people", k) for k in outputs},
    )


def calibration_plan():
    # Five score equations identify five parameters. Travel time is reserved
    # for diagnosis. The car share follows from the other three shares.
    weights = [1.0, 1.0, 1.0, 0.0001, 0.0001]
    return CalibrationPlan(
        travel_model(),
        population="people",
        inputs={k: k for k in ATTRIBUTES},
        parameters=dict(
            air_bias=(-10.0, 10.0),
            train_bias=(-10.0, 10.0),
            bus_bias=(-10.0, 10.0),
            cost_effect=(-15.0, 0.0),
            wait_effect=(-15.0, 0.0),
        ),
        moments={k: k + "_chosen" for k in ("air", "train", "bus", "gcost", "wait")},
        checks={"car": "car_chosen", "travel": "travel_chosen"},
        weights=[
            [w if j == i else 0.0 for j in range(5)] for i, w in enumerate(weights)
        ],
    )


def estimate(data):
    return calibration_plan().fit(
        data, key="person", holdout=0.2, split_seed=42, group_by="party"
    )


def main():
    root = Path("artifacts/calibration")
    result = estimate(travelers(root / "TravelMode.csv"))
    print(result.estimation.rows["status"], result.estimates, flush=True)
    (root / "travel.json").write_text(result.to_json())
    (root / "summary.json").write_text(json.dumps(result.rows["summary"], indent=2))
    (root / "choice_scores.json").write_text(
        json.dumps(result.choice_scores(MODES), indent=2)
    )
    print(
        result.report(
            root / "travel.html",
            title="Sydney to Melbourne",
            percentages=MODES,
            choices=MODES,
            labels={
                "gcost": "Generalized cost",
                "wait": "Terminal wait",
                "travel": "In-vehicle time",
                "car": "Car",
                "air": "Air",
                "train": "Train",
                "bus": "Bus",
            },
            description="Travel choices from the AER TravelMode dataset. Each traveler can fly, take the train or bus, or drive. The model uses generalized cost, terminal wait and a preference for each mode relative to driving.",
        )
    )


if __name__ == "__main__":
    main()
