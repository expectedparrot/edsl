"""Repeated one-period gigs with costly applications and adaptive beliefs.

Run with python -m edsl.examples.shared_state.labor_market. All behavior is
part of the EDSL plan. Python draws the synthetic population once, before
crossing policies and trial seeds, and summarizes the resulting rows.
"""

import csv
import json
import math
from pathlib import Path
import random
from statistics import fmean
import subprocess

from edsl.sharedstate import (
    Command,
    Each,
    Machine,
    Member,
    MultinomialLogit,
    Param,
    Population,
    Simulation,
    SimulationResults,
    StateType as T,
    Views,
    arg,
    assign,
    choose,
    constant,
    expr,
    field,
    filter_items,
    fold,
    local,
    map_sequence,
    state_field,
)


def worker(n, dimensions):
    # Compute all static match outputs once. Both vectors live in the plan.
    def term(k):
        return arg("skills").at(k) * local("job").at(k)

    dot = term(0)
    for k in range(1, dimensions):
        dot = dot + term(k)
    outputs = map_sequence(arg("tasks"), item="job", value_expr=dot)

    # Workers expect to split the output equally with the firm. Their
    # perceived hiring odds ignore differences in competitors' productivity.
    j = local("j")
    revenue = field("outputs").at(j) * 0.5
    value = revenue / (field("rivals").at(j) + 1.0) - arg("cost") * arg("cost_scale")
    menu = map_sequence(
        constant("indices"),
        item="j",
        value_expr={"id": expr("concat", j), "net": value},
    )
    # Weight sitting out like n zero-value jobs. At zero net value everywhere
    # the application probability is 1/2, independent of the menu size.
    policy = MultinomialLogit(
        {"net": 1 / 0.06}, outside_option={"id": "skip", "utility": math.log(n)}
    )
    applied = field("application")
    slot = constant("slots").indexed_get(applied, 0)
    observed = arg("counts").at(j) - choose(applied == expr("concat", j), 1, 0)
    prior = field("rivals").at(j)
    updated = map_sequence(
        constant("indices"),
        item="j",
        value_expr=prior + arg("learning") * (observed - prior),
    )
    vector = T.sequence(T.number())
    return Machine(
        name="Worker",
        constants={"indices": list(range(n)), "slots": {str(i): i for i in range(n)}},
        fields={
            "outputs": state_field(vector, []),
            "rivals": state_field(vector, [1.0] * n),
            "application": state_field(T.text(), "skip"),
        },
        commands={
            "prepare": Command(
                {"skills": vector, "tasks": T.sequence(vector)},
                (assign("outputs", outputs),),
            ),
            "apply": Command(
                {"cost": T.number(minimum=0), "cost_scale": T.number(minimum=0)},
                (assign("application", policy.choose(menu)),),
            ),
            "learn": Command(
                {
                    "counts": T.sequence(T.integer()),
                    "learning": T.number(minimum=0, maximum=1),
                },
                (assign("rivals", updated),),
            ),
        },
        view={
            "application": applied,
            "output": choose(applied == "skip", 0.0, field("outputs").at(slot)),
        },
    )


def vacancy(n):
    # Each job sees the same simultaneous applications. The first worker in
    # roster order wins an exact tie. An empty pool keeps the sentinel -1.
    i, best = local("i"), local("best")
    applicants = filter_items(
        constant("indices"), item="i", predicate=arg("applications").at(i) == arg("id")
    )
    winner = fold(
        applicants,
        -1,
        item="i",
        accumulator="best",
        body=choose(
            (best < 0) | (arg("outputs").at(i) > arg("outputs").at(best)), i, best
        ),
    )
    return Machine(
        name="Job",
        constants={"indices": list(range(n))},
        fields={
            "tasks": state_field(T.sequence(T.number()), []),
            "count": state_field(T.integer(), 0),
            "hire": state_field(T.integer(), -1),
        },
        commands={
            "post": Command(
                {"tasks": T.sequence(T.number())}, (assign("tasks", arg("tasks")),)
            ),
            "hire": Command(
                {
                    "applications": T.sequence(T.text()),
                    "outputs": T.sequence(T.number()),
                    "id": T.text(),
                },
                (assign("count", applicants.length()), assign("hire", winner)),
            ),
        },
        view={key: field(key) for key in ("tasks", "count", "hire")},
    )


def labor_market(n=100, dimensions=5, rounds=30, population_seed=42):
    """Generate n workers and n jobs. Simulation seeds vary the logit draws."""
    if type(n) is not int or n < 1 or type(dimensions) is not int or dimensions < 1:
        raise ValueError("n and dimensions must be positive integers")
    rng = random.Random(population_seed)

    def vector():
        return [rng.random() for _ in range(dimensions)]

    workers = [{"skills": vector(), "cost": rng.uniform(0.2, 0.65)} for _ in range(n)]
    jobs = [{"id": str(j), "tasks": vector()} for j in range(n)]
    applications = Views("workers", "application")
    counts = Views("jobs", "count")
    return Simulation(
        machines={
            "workers": Population(worker(n, dimensions), members=workers),
            "jobs": Population(vacancy(n), members=jobs),
        },
        setup=[
            Each("jobs", "post", {"tasks": Member("tasks")}),
            Each(
                "workers",
                "prepare",
                {"skills": Member("skills"), "tasks": Views("jobs", "tasks")},
            ),
        ],
        schedule=[
            Each(
                "workers",
                "apply",
                {"cost": Member("cost"), "cost_scale": Param("cost_scale")},
            ),
            Each(
                "jobs",
                "hire",
                {
                    "id": Member("id"),
                    "applications": applications,
                    "outputs": Views("workers", "output"),
                },
            ),
            Each("workers", "learn", {"counts": counts, "learning": Param("learning")}),
        ],
        max_rounds=rounds,
        parameters={"learning": 0.25, "cost_scale": 1.0},
        record={
            "applications": applications,
            "counts": counts,
            "hires": Views("jobs", "hire"),
        },
    )


def observations(plan, results):
    """Reconstruct the pools independently and account for all applications."""
    workers = plan.machines["workers"].members
    jobs = plan.machines["jobs"].members
    productivity = [
        [sum(x * y for x, y in zip(w["skills"], j["tasks"], strict=True)) for j in jobs]
        for w in workers
    ]
    for row in results.rows["rounds"]:
        if row["round"] == 0:
            continue
        pools = [[] for _ in jobs]
        fees = 0.0
        for i, (w, application) in enumerate(
            zip(workers, row["applications"], strict=True)
        ):
            if application != "skip":
                pools[int(application)].append(i)
                fees += w["cost"] * row["param.cost_scale"]
        output = 0.0
        for j, (pool, count, hire) in enumerate(
            zip(pools, row["counts"], row["hires"], strict=True)
        ):
            best = max(pool, key=lambda i: productivity[i][j], default=-1)
            if len(pool) != count or hire != best:
                raise ValueError(
                    f"Inconsistent hiring at job {j} in run {row['run_id']}, round {row['round']}"
                )
            if hire != -1:
                output += productivity[hire][j]
        yield dict(
            cost_scale=row["param.cost_scale"],
            learning=row["param.learning"],
            seed=row["seed"],
            round=row["round"],
            applications=sum(row["counts"]),
            hires=sum(i != -1 for i in row["hires"]),
            busiest=max(row["counts"]),
            output=output,
            costs=fees,
            worker_net=0.5 * output - fees,
            net_output=output - fees,
        )


def experiment():
    """Pair choice draws across fixed vs adaptive beliefs and two costs."""
    return (
        labor_market().grid(learning=[0.0, 0.25], cost_scale=[1.0, 0.5]).replicate(20)
    )


def main():
    root = Path("artifacts/labor_market")
    root.mkdir(parents=True, exist_ok=True)
    plan = experiment()
    (root / "plan.json").write_text(plan.to_json(), encoding="utf-8")
    compiled = plan.compile(optimize=True)
    binary = compiled.build()
    raw = subprocess.check_output([binary, "--require-typed"], text=True)
    results = SimulationResults.from_json(raw)
    if len(results.rows["runs"]) != plan.run_count or any(
        r["rejections"] or r["round"] != plan.max_rounds for r in results.rows["runs"]
    ):
        raise ValueError("Incomplete trial")
    (root / "results.json").write_text(raw, encoding="utf-8")
    rows = list(observations(plan, results))
    with (root / "rounds.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)

    summary = []
    for cost in plan.axes["cost_scale"]:
        for rate in plan.axes["learning"]:
            sample = [
                r
                for r in rows
                if r["cost_scale"] == cost and r["learning"] == rate and r["round"] > 10
            ]
            summary.append(
                dict(
                    cost_scale=cost,
                    learning=rate,
                    **{
                        k: fmean(r[k] for r in sample)
                        for k in (
                            "applications",
                            "hires",
                            "busiest",
                            "output",
                            "costs",
                            "worker_net",
                            "net_output",
                        )
                    },
                )
            )
    text = json.dumps(
        dict(
            first_round=11,
            last_round=plan.max_rounds,
            trials_per_cell=plan.repetitions,
            means=summary,
        ),
        indent=2,
    )
    (root / "summary.json").write_text(text + "\n", encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
