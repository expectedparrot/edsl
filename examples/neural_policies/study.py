"""Does a move tell us whether a resident wanted to leave?

Run from the checkout with python -m examples.neural_policies.study output-dir.
Training only requires scikit-learn and NumPy. The exported EDSL plans stand alone.
"""

import argparse
import csv
import json
from dataclasses import replace
from pathlib import Path
from statistics import mean

from edsl.examples.shared_state.schelling import schelling
from edsl.sharedstate import NeuralNetwork, Simulation, Views


def observations(seed):
    """One person per row, using only information from before the lottery."""
    plan = schelling(side=10, vacancies=10, seed=seed, max_rounds=1)
    result = plan.run(
        record={
            "board": Views("sites", "id"),
            "ids": Views("residents", "id"),
            "same": Views("residents", "same"),
            "occupied": Views("residents", "occupied"),
            "requests": Views("residents", "move"),
        }
    )
    rows = result.rows["rounds"]
    start = rows[0]
    end = rows[-1]
    positions = {name: i for i, name in enumerate(start["board"]) if name}
    for i, name in enumerate(start["ids"]):
        requested = start["requests"][i]
        moved = end["board"][positions[name]] != name
        assert not moved or requested
        yield {
            "seed": seed,
            "id": name,
            "same": start["same"][i],
            "occupied": start["occupied"][i],
            "requested": int(requested),
            "moved": int(moved),
        }


def fit(train, test, target):
    """Same architecture and observations, different dependent variable."""
    import numpy as np
    from sklearn.neural_network import MLPClassifier

    inputs = ["same", "occupied"]

    def features(rows):
        return [[r[k] for k in inputs] for r in rows]

    model = MLPClassifier(
        hidden_layer_sizes=(4,),
        activation="tanh",
        solver="lbfgs",
        random_state=7,
        max_iter=1500,
        alpha=0.1,
    )
    model.fit(features(train), [r[target] for r in train])
    policy = NeuralNetwork.from_sklearn(model, inputs=inputs)
    scores = [policy.forward(*x) for x in features(test)]
    np.testing.assert_allclose(
        scores, model.predict_proba(features(test))[:, 1], atol=1e-12, rtol=1e-12
    )
    return policy, scores


def save_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)


def render_report(directory, side):
    """Generate an offline comparison from saved runs and the full decision table."""

    def records(name):
        with (directory / f"{name}.csv").open(encoding="utf-8", newline="") as f:
            return list(csv.DictReader(f))

    def read(name):
        return (directory / name).read_text(encoding="utf-8")

    labels = ["requested", "moved"]
    train, test = records("train"), records("test")
    models = [NeuralNetwork.from_json(read(f"{name}.policy.json")) for name in labels]
    summaries = iter(records("trials"))
    runs = []
    for name in ["rule", *labels]:
        for final in json.loads(read(f"{name}.results.json"))["runs"]:
            row = next(summaries)
            assert row["policy"] == name and int(row["seed"]) == final["seed"]
            runs.append(
                {
                    "policy": name,
                    "seed": final["seed"],
                    "cutoff": final.get("param.cutoff"),
                    "initial_requests": int(row["initial_requests"]),
                    "rounds": final["round"],
                    "similarity": final["similarity"],
                    "stop_reason": final["stop_reason"],
                    "grid": "".join(p[:1] or "." for p in final["residents"]),
                }
            )
    payload = {
        "side": side,
        "runs": runs,
        "train": {
            "n": len(train),
            **{k: sum(int(r[k]) for r in train) for k in labels},
        },
        "test": {
            "n": len(test),
            "requested": sum(int(r["requested"]) for r in test),
            "correct": [
                sum((float(r[f"score_{k}"]) > 0.5) == int(r["requested"]) for r in test)
                for k in labels
            ],
        },
        "choices": [
            {
                "s": s,
                "o": o,
                "rule": s < o * 0.4,
                "scores": [model.forward(s, o) for model in models],
            }
            for o in range(9)
            for s in range(o + 1)
        ],
    }
    template = Path(__file__).with_name("report.html.j2").read_text(encoding="utf-8")
    data = json.dumps(payload, allow_nan=False).replace("<", "\\u003c")
    (directory / "report.html").write_text(
        template.replace("__STUDY_DATA__", data), encoding="utf-8"
    )


def study(directory, *, backend="rust", side=50, repetitions=3):
    # Hold out complete cities to avoid splitting neighbors between train and test.
    train = [r for seed in range(10, 22) for r in observations(seed)]
    test = [r for seed in range(22, 26) for r in observations(seed)]
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=False)
    save_csv(directory / "train.csv", train)
    policies = {"rule": None}
    for target in ("requested", "moved"):
        policy, scores = fit(train, test, target)
        for row, score in zip(test, scores):
            row[f"score_{target}"] = score
        (directory / f"{target}.policy.json").write_text(
            policy.to_json(), encoding="utf-8"
        )
        policies[target] = NeuralNetwork.from_json(policy.to_json())
        agreement = mean(
            int(p > 0.5) == row["requested"] for row, p in zip(test, scores)
        )
        print(f"Trained on {target}, held-out request accuracy {agreement:.1%}")
    save_csv(directory / "test.csv", test)

    summaries = []
    initial_board = None
    for name, policy in policies.items():
        plan = schelling(side=side, vacancies=side**2 // 10, seed=42, policy=policy)
        if policy is not None:
            plan = plan.grid(cutoff=[0.25, 0.5])
        design = replace(plan, repetitions=repetitions)
        path = directory / f"{name}.plan.json"
        path.write_text(design.to_json(), encoding="utf-8")
        trials = Simulation.from_json(path.read_text(encoding="utf-8")).run(
            backend=backend
        )
        (directory / f"{name}.results.json").write_text(
            trials.to_json(), encoding="utf-8"
        )
        starts = {r["run_id"]: r for r in trials.rows["rounds"] if r["round"] == 0}
        for row in trials.rows["runs"]:
            start = starts[row["run_id"]]
            if initial_board is None:
                initial_board = start["residents"]
            assert start["residents"] == initial_board
            summaries.append(
                {
                    "policy": name,
                    "seed": row["seed"],
                    "cutoff": row.get("param.cutoff", ""),
                    "initial_requests": start["unhappy"],
                    "rounds": row["round"],
                    "final_requests": row["unhappy"],
                    "similarity": row["similarity"],
                    "stop_reason": row["stop_reason"],
                }
            )
    save_csv(directory / "trials.csv", summaries)
    render_report(directory, side)
    return summaries


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory")
    parser.add_argument("--backend", choices=["python", "rust"], default="rust")
    parser.add_argument("--side", type=int, default=50, choices=[10, 20, 50])
    parser.add_argument("--repetitions", type=int, default=3)
    for trial in study(**vars(parser.parse_args())):
        print(trial)
