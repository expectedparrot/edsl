"""Two applications of the same compiled estimator, using synthetic data only."""

import json
from pathlib import Path
from time import perf_counter

from edsl.sharedstate import (
    Call,
    Command,
    Each,
    Equilibrium,
    FixedPoint,
    GMM,
    Machine,
    Member,
    Moment,
    Param,
    Population,
    Regret,
    Simulation,
    StateType as T,
    View,
    Views,
    arg,
    assign,
    current_value,
    exp,
    expr,
    field,
    let,
    local,
    logsumexp,
    splitmix_integer,
    state_field,
)


def service_times(batch=2048):
    """A service takes a fixed setup time plus a uniform random duration.

    The observed mean and raw second moment come from a population with
    setup = 2 and width = 3. Use common random draws across proposals.
    """
    u = splitmix_integer(
        current_value("seed"), 0, 1 << 40, scope="service", key="duration"
    ) / float(1 << 40)
    duration = arg("setup") + u * arg("width")
    machine = Machine(
        "Service",
        {},
        {"duration": state_field(T.number(), 0.0)},
        {
            "serve": Command(
                dict(setup=T.number(), width=T.number()),
                (assign("duration", duration),),
            )
        },
        {"time": field("duration"), "square": field("duration") * field("duration")},
    )
    s = Simulation(
        {"server": machine},
        [Call("server", "serve", dict(setup=Param("setup"), width=Param("width")))],
        max_rounds=1,
        parameters=dict(setup=1.0, width=4.0),
        seed=723,
        repetitions=batch,
        record={k: View("server", k) for k in machine.view},
    )
    return GMM(
        s,
        {"setup": (0.0, 4.0), "width": (0.1, 6.0)},
        (Moment("time", 3.5), Moment("square", 13.0)),
    )


def _demand(invert):
    """Two products and an outside good. Integrate two equally likely tastes."""
    inputs = dict(
        price_a=T.number(),
        price_b=T.number(),
        alpha=T.number(),
        spread=T.number(),
        qa=T.sequence(T.number()),
        qb=T.sequence(T.number()),
        z=T.number(),
    )
    i = current_value("index")
    qa, qb = arg("qa").at(i), arg("qb").at(i)

    def share(item, alpha):
        a = qa - alpha * arg("price_a")
        b = qb - alpha * arg("price_b")
        return let(
            "a",
            a,
            let("b", b, exp(local(item) - logsumexp([local("a"), local("b"), 0.0]))),
        )

    outcomes = {}
    for item, q in (("a", qa), ("b", qb)):
        s = (
            share(item, arg("alpha") - arg("spread"))
            + share(item, arg("alpha") + arg("spread"))
        ) * 0.5
        if invert:
            inputs[item] = T.number()
            outcomes["next_" + item] = q + expr("log", arg(item)) - expr("log", s)
        else:
            outcomes[item] = s
    if invert:
        # One observation per market. Average the recovered demand shocks
        # across products before interacting them with the cost shifter.
        z = arg("z")
        outcomes.update(
            error=((qa - 1.0) + (qb - 1.5)) * 0.5, z=z, z2=z * z, z3=z * z * z
        )
    return Machine(
        "Market",
        {},
        {k: state_field(T.number(), 0.0) for k in outcomes},
        {"measure": Command(inputs, tuple(assign(k, v) for k, v in outcomes.items()))},
        {k: field(k) for k in outcomes},
    )


def _plan(records, params, *, invert):
    machine = _demand(invert)
    arguments = {
        k: Param(k) if k in params else Member(k)
        for k in machine.commands["measure"].inputs
    }
    return Simulation(
        {"markets": Population(machine, members=records)},
        [Each("markets", "measure", arguments)],
        max_rounds=1,
        history=False,
        parameters=params,
        record={k: Views("markets", k) for k in machine.view},
    )


def market_data():
    """Cross independent cost and quality shocks exactly to check identification."""
    records = []
    shocks = []
    for j in range(-5, 6):
        z = j / 5.0
        for shock in (-0.24, -0.12, -0.04, 0.04, 0.12, 0.24):
            # Price is correlated with unobserved quality. Only z is excluded
            # from utility and independent of the unobserved quality shock.
            records.append(
                dict(
                    price_a=1.2 + 0.85 * z + 0.6 * shock,
                    price_b=2.0 + 1.1 * z + 0.5 * shock,
                    z=z,
                )
            )
            shocks.append(shock)
    s = _plan(
        records,
        dict(
            alpha=1.1,
            spread=0.38,
            qa=[1.0 + x for x in shocks],
            qb=[1.5 + x for x in shocks],
        ),
        invert=False,
    )
    c = s.compile(optimize=True)
    if not c.is_typed:
        raise RuntimeError("Demand plan needs typed Rust")
    row = c.run().rows["runs"][0]
    return [
        dict(**record, a=a, b=b)
        for record, a, b in zip(records, row["a"], row["b"], strict=True)
    ]


def demand_fit(records):
    """Nested demand inversion and two-step IV GMM given measured qualities."""
    if not records or any(
        r["a"] <= 0 or r["b"] <= 0 or r["a"] + r["b"] >= 1 for r in records
    ):
        raise ValueError("Expected positive inside and outside shares")
    s = _plan(
        records,
        dict(alpha=0.9, spread=0.22, qa=[0.0] * len(records), qb=[0.0] * len(records)),
        invert=True,
    )
    inversion = Equilibrium(
        s,
        updates=(FixedPoint("qa", "next_a", 1.0), FixedPoint("qb", "next_b", 1.0)),
        convergence=Regret(residual_tolerance=1e-10, max_iterations=400),
    )
    return GMM(
        inversion,
        bounds={"alpha": (0.8, 1.6), "spread": (0.05, 0.65)},
        moments=tuple(Moment("error", instrument=z) for z in (None, "z", "z2", "z3")),
        two_step=True,
    )


def pricing_experiment(fit, root=None):
    """Transfer estimated preferences to a new hypothetical two-product market."""
    from .product_market import BuyerType, ProductMarket, experiment

    if not fit.rows["converged"]:
        raise ValueError("Check convergence before using the estimated preferences")
    alpha, spread = fit.estimates["alpha"], fit.estimates["spread"]
    market = ProductMarket(
        quality=(1.0, 1.5),
        costs=(0.4, 0.7),
        owners=(0, 1),
        types=tuple(
            BuyerType(0.5, slope, (0.0, 0.0))
            for slope in (alpha - spread, alpha + spread)
        ),
    )
    return experiment(market, merged_owners=(0, 0), root=root)


def main():
    root = Path("artifacts/equilibrium/estimation")
    root.mkdir(exist_ok=True, parents=True)
    records = market_data()
    (root / "markets.json").write_text(json.dumps(records, indent=2))
    for name, study in [("demand", demand_fit(records)), ("service", service_times())]:
        (root / f"{name}_problem.json").write_text(study.to_json())
        c = study.compile()
        c.build()
        start = perf_counter()
        fit = c.run()
        elapsed = perf_counter() - start
        (root / f"{name}_results.json").write_text(fit.to_json())
        print(
            name,
            round(elapsed, 3),
            {
                k: fit.rows[k]
                for k in (
                    "status",
                    "estimates",
                    "standard_errors",
                    "objective",
                    "validation_objective",
                    "trials",
                )
            },
            flush=True,
        )
        if not fit.rows["converged"]:
            raise RuntimeError(f"{name} did not converge")
        if name == "demand":
            prices = pricing_experiment(fit, root / "pricing")
            (root / "pricing" / "summary.json").write_text(json.dumps(prices, indent=2))
            print(
                "Independent and common ownership",
                prices["baseline"]["prices"],
                prices["merger"]["prices"],
                flush=True,
            )


if __name__ == "__main__":
    main()
