"""Estimate competition and audit a job seeker's policy with general EDSL plans."""

from dataclasses import replace
from pathlib import Path

from edsl.sharedstate import (
    BestResponse,
    EmpiricalCDF,
    Equilibrium,
    Param,
    Regret,
    StateType as T,
    View,
    Views,
    arg,
    assign,
    choose,
    current_value,
    expr,
    field,
    filter_items,
    fold,
    local,
    map_sequence,
    reduce,
    state_field,
    take,
)
from .plan import BINS, POINTS, STEP, cap, plan


def expectations(batch=8192):
    """Leave one worker out and observe the final successful type for each job."""
    s = plan(batch)
    job = s.machine("jobs")
    rank = job.commands["rank"]
    bid = local("bid")
    applicants = filter_items(
        arg("bids"), item="bid", predicate=bid.get("job") == current_value("index")
    )
    candidates = map_sequence(
        applicants,
        item="bid",
        value_expr=dict(
            worker=bid.get("worker"),
            value=bid.get("output") - arg("reserves").at(bid.get("worker")),
        ),
    )
    cutoff = fold(
        field("candidates"),
        -1.0,
        item="bid",
        accumulator="v",
        body=choose(bid.get("worker") == field("hire"), bid.get("value"), local("v")),
    )
    quality = expr("floor", (reduce("sum", field("tasks")) * 0.5 - 0.625) * 8.0)
    rank = replace(
        rank,
        inputs={**rank.inputs, "reserves": T.sequence(T.number())},
        effects=(*rank.effects, assign("candidates", candidates)),
    )
    job = replace(
        job,
        fields={**job.fields, "candidates": state_field(T.sequence(T.any()), [])},
        commands={**job.commands, "rank": rank},
        view={**job.view, "threshold": cutoff, "group": cap(quality, 0, BINS - 1)},
    )
    setup = list(s.setup)
    setup[-1] = replace(
        setup[-1], inputs={**setup[-1].inputs, "reserves": Views("workers", "reserve")}
    )
    # Subtracting the entire job count forces worker zero to sample no jobs.
    s = replace(
        s,
        seed=200000,
        setup=setup,
        parameters={**s.parameters, "probe": 0, "extra": -20},
        machines={**s.machines, "jobs": replace(s.machines["jobs"], machine=job)},
        record=dict(threshold=Views("jobs", "threshold"), group=Views("jobs", "group")),
    )
    return Equilibrium(
        s,
        updates=(
            EmpiricalCDF(
                "cdf",
                "threshold",
                rate=0.25,
                points=POINTS,
                step=STEP,
                group="group",
                integral="areas",
            ),
        ),
        convergence=Regret(residual_tolerance=0.035),
    )


def response(fit, batch=1024):
    """Jointly vary one entrant's search, application cap and bid shading."""
    s = plan(batch)
    estimates = fit.fitted().parameters
    worker = s.machine("workers")
    buy, consider = worker.commands["buy"], worker.commands["consider"]
    buy = replace(buy, effects=(*buy.effects, assign("price", arg("price"))))
    consider = replace(
        consider,
        inputs={**consider.inputs, "limit": T.integer()},
        effects=(
            *consider.effects,
            assign(
                "limit",
                choose(current_value("index") == arg("probe"), arg("limit"), 20),
            ),
        ),
    )
    bids = worker.view["bids"]
    sent = choose(
        field("limit") == 20,
        bids,
        take(
            reduce(
                "sort_records", bids, fields=["gain", "job"], descending=[True, False]
            ),
            field("limit"),
        ),
    )
    q = local("q")
    net = fold(
        field("quotes"),
        0.0,
        item="q",
        accumulator="total",
        body=choose(
            field("held") == q.get("job"),
            q.get("wage") - field("reserve"),
            local("total"),
        ),
    )
    worker = replace(
        worker,
        fields={
            **worker.fields,
            "limit": state_field(T.integer(), 20),
            "price": state_field(T.number(), 0.0),
        },
        commands={**worker.commands, "buy": buy, "consider": consider},
        view={
            **worker.view,
            "bids": sent,
            "utility": net
            - field("fee") * sent.length()
            - field("price") * field("sample").length(),
        },
    )
    setup = list(s.setup)
    setup[3] = replace(setup[3], inputs={**setup[3].inputs, "limit": Param("limit")})
    s = replace(
        s,
        setup=setup,
        parameters={
            **s.parameters,
            "probe": 0,
            "limit": 20,
            "cdf": estimates["cdf"],
            "areas": estimates["areas"],
        },
        machines={
            **s.machines,
            "workers": replace(s.machines["workers"], machine=worker),
        },
        record={"utility": View("workers", "utility", index=0)},
    )
    return Equilibrium(
        s,
        strategies=(
            BestResponse(
                "entrant",
                "utility",
                dict(extra=[-1, 0, 1], shift=[-0.05, 0.0, 0.05], limit=[1, 2, 20]),
            ),
        ),
        convergence=Regret(tolerance=0.005, max_iterations=4),
    )


def main():
    root = Path("artifacts/equilibrium")
    root.mkdir(exist_ok=True, parents=True)

    def run(name, problem):
        (root / f"{name}_problem.json").write_text(problem.to_json())
        fit = problem.solve()
        (root / f"{name}_results.json").write_text(fit.to_json())
        print(
            name,
            {k: v for k, v in fit.rows["solutions"][0].items() if k != "parameters"},
            flush=True,
        )
        return fit

    fit = run("competition", expectations())
    audit = run("entrant", response(fit))
    print(audit.rows["iterations"][-1]["policies"])


if __name__ == "__main__":
    main()
