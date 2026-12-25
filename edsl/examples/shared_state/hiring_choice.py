"""Fit a logit on synthetic hiring records and run paired offer experiments.

Run with python -m edsl.examples.shared_state.hiring_choice. Fitting needs
NumPy. The experiment uses Rust and Cargo, with no inference provider.
"""

from collections import Counter
import json
from pathlib import Path
import random

from edsl.sharedstate import ChoiceModel, MultinomialLogit, Process, Simulation


OUTSIDE = {"id": "no_hire", "utility": 0.0}
FEATURES = ("hire", "hourly_rate", "rating_above_four")


def applicant(name, rate, rating):
    # The inside-only constant estimates a baseline preference for hiring.
    return {"id": name, "hire": 1, "hourly_rate": rate, "rating_above_four": rating - 4}


def synthetic_history(n=3000):
    """Variable applicant pools and observed decisions, including no hire."""
    rng = random.Random(76)
    truth = MultinomialLogit(
        {"hire": 2.0, "hourly_rate": -0.08, "rating_above_four": 1.25},
        outside_option=OUTSIDE,
    )
    pools, decisions = [], []
    for _ in range(n):
        pool = [
            applicant(str(i), rng.randint(15, 50), rng.uniform(3, 5))
            for i in range(rng.randint(1, 5))
        ]
        probabilities = truth.probabilities(pool)
        pools.append(pool)
        decisions.append(
            rng.choices(list(probabilities), list(probabilities.values()))[0]
        )
    return pools, decisions


def hiring_plan(model, pool, repetitions=5000):
    employer = (
        Process("employer")
        .wait(48)
        .choose(alternatives="applications", model=model, save_as="selected_worker")
        .finish()
    )
    return Simulation(
        processes={"employers": employer},
        population=[{"applications": pool}],
        until=72,
    ).replicate(repetitions)


def main():
    root = Path("artifacts/hiring_choice")
    root.mkdir(parents=True, exist_ok=True)
    model = MultinomialLogit.fit(
        *synthetic_history(), features=FEATURES, outside_option=OUTSIDE
    )
    (root / "model.json").write_text(model.to_json(), encoding="utf-8")
    policy = ChoiceModel.from_json((root / "model.json").read_text(encoding="utf-8"))
    summary = []
    # Hold the competing offer and random stream fixed across prices.
    for rate in (20, 30, 40):
        pool = [applicant("A", rate, 4.6), applicant("B", 30, 4.6)]
        plan = hiring_plan(policy, pool)
        saved = plan.to_json()
        (root / f"offer_{rate}.json").write_text(saved, encoding="utf-8")
        restored = Simulation.from_json(saved)
        rows = restored.run(backend="rust", optimize=True).rows["runs"]
        counts = Counter()
        for row in rows:
            if row["rejections"] or row["stop_reason"] != "until":
                raise ValueError("Incomplete trial")
            (decision,) = row["selected_worker"]
            counts[decision["choice"]] += 1
        probabilities = policy.probabilities(pool)
        summary.append(
            dict(
                rate=rate,
                trials=len(rows),
                predicted=probabilities,
                simulated={k: counts[k] / len(rows) for k in probabilities},
            )
        )
    report = json.dumps(
        dict(coefficients=policy.coefficients, offers=summary), indent=2
    )
    (root / "summary.json").write_text(report + "\n", encoding="utf-8")
    print(report)


if __name__ == "__main__":
    main()
