"""Recover synthetic employer preferences and measure repeat hiring in Rust."""

from collections import Counter
import json
import math
from pathlib import Path
import random

from edsl.sharedstate import (
    ChoiceModel,
    MixedLogit,
    MultinomialLogit,
    Process,
    Simulation,
)
from .hiring_choice import OUTSIDE

FEATURES = ("hire", "price_premium", "specialist")
MEANS = dict(hire=0.5, price_premium=-0.8, specialist=0.25)
SPREAD = 1.5


def offers(generalist, specialist):
    return [
        dict(
            id="generalist", hire=1, price_premium=(generalist - 30) / 10, specialist=0
        ),
        dict(
            id="specialist", hire=1, price_premium=(specialist - 30) / 10, specialist=1
        ),
    ]


def history(employers=500, rounds=8):
    """Each employer has a stable preference for specialist versus generalist work."""
    rng = random.Random(203)
    menus, winners, ids = [], [], []
    for i in range(employers):
        coefficients = {**MEANS, "specialist": rng.gauss(MEANS["specialist"], SPREAD)}
        policy = MultinomialLogit(coefficients, outside_option=OUTSIDE)
        for _ in range(rounds):
            menu = offers(rng.randint(15, 45), rng.randint(15, 45))
            shares = policy.probabilities(menu)
            menus.append(menu)
            winners.append(rng.choices(list(shares), list(shares.values()))[0])
            ids.append(f"employer_{i}")
    return menus, winners, ids


def estimate(order=25):
    menus, winners, ids = history()
    return MixedLogit.fit(
        menus,
        winners,
        actor_ids=ids,
        features=FEATURES,
        random_features=["specialist"],
        outside_option=OUTSIDE,
        order=order,
    )


def experiment(model, trials=5000):
    employer = (
        Process("employer")
        .choose("applications", model=model, save_as="first")
        .wait(30)
        .choose("applications", model=model, save_as="second")
        .finish()
    )
    return Simulation(
        processes={"employers": employer}, population=[{"applications": offers(30, 30)}]
    ).replicate(trials)


def summarize(model, rows):
    # Keep marginal shares fixed. Independent tastes would repeat with
    # probability sum(p_i^2), including two decisions to hire nobody.
    menu = offers(30, 30)
    shares = model.probabilities(menu, order=51)
    independent = sum(p * p for p in shares.values())
    predicted = sum(
        math.exp(model.log_likelihood([menu, menu], [k, k], actor_ids=[0, 0], order=51))
        for k in shares
    )
    counts = Counter()
    for row in rows:
        if row["rejections"] or row["stop_reason"] != "until":
            raise ValueError("Incomplete trial")
        (first,) = row["first"]
        (second,) = row["second"]
        counts[first["choice"], second["choice"]] += 1
    same = sum(counts[k, k] for k in shares) / len(rows)
    return dict(
        trials=len(rows),
        shares=shares,
        independent_repeat=independent,
        predicted_repeat=predicted,
        simulated_repeat=same,
    )


def main():
    root = Path("artifacts/mixed_hiring")
    root.mkdir(parents=True, exist_ok=True)
    fitted = estimate()
    (root / "model.json").write_text(fitted.to_json(), encoding="utf-8")
    model = ChoiceModel.from_json(fitted.to_json())
    plan = experiment(model)
    (root / "plan.json").write_text(plan.to_json(), encoding="utf-8")
    rows = (
        Simulation.from_json(plan.to_json())
        .run(backend="rust", optimize=True)
        .rows["runs"]
    )
    report = dict(means=model.means, stddevs=model.stddevs, **summarize(model, rows))
    text = json.dumps(report, indent=2)
    (root / "summary.json").write_text(text + "\n", encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
