"""Differentiated products, share inversion and multi-product pricing.

Python specifies the actors and saves results. The fixed-point maps, demand,
derivatives and pricing decisions are ordinary EDSL expressions compiled to Rust.
See https://pyblp.readthedocs.io/en/stable/background.html
"""

from dataclasses import dataclass, replace
import json
import math
from pathlib import Path

from edsl.sharedstate import (
    Command,
    Each,
    Equilibrium,
    FixedPoint,
    Machine,
    Member,
    Param,
    Population,
    Regret,
    Simulation,
    StateType as T,
    Views,
    View,
    arg,
    assign,
    choose,
    constant,
    current_value,
    exp,
    expr,
    field,
    local,
    let,
    logsumexp,
    map_sequence,
    reduce,
    state_field,
)

VECTOR = T.sequence(T.number())


def buyers(n):
    """Integrate out individual logit shocks, including the no-purchase choice."""
    j = local("j")
    utilities = map_sequence(
        constant("products"),
        item="j",
        value_expr=(
            arg("quality").at(j)
            + arg("taste").at(j)
            - arg("alpha") * arg("prices").at(j)
        ),
    )
    # Outside utility is zero. Keep its probability last.
    return Machine(
        "Buyer",
        {"products": list(range(n))},
        {
            "utilities": state_field(VECTOR, [0.0]),
            "scale": state_field(T.number(), 0.0),
        },
        {
            "choose": Command(
                dict(
                    quality=VECTOR,
                    prices=VECTOR,
                    taste=VECTOR,
                    alpha=T.number(),
                    weight=T.number(),
                ),
                (
                    assign("utilities", utilities + [0.0]),
                    assign("scale", arg("weight") / arg("alpha")),
                ),
            )
        },
        {
            "prob": let(
                "inclusive",
                logsumexp(field("utilities")),
                map_sequence(
                    field("utilities"),
                    item="u",
                    value_expr=exp(local("u") - local("inclusive")),
                ),
            ),
            "benefit": field("scale") * logsumexp(field("utilities")),
        },
    )


def sellers(owners, types, invert):
    """One decision per product, accounting for all products of its owner."""
    i, j, k = local("i"), current_value("index"), local("k")

    def total(index, body):
        return reduce(
            "sum",
            map_sequence(
                constant("buyers" if index == "i" else "products"),
                item=index,
                value_expr=body,
            ),
        )

    p = arg("prob").at(i)
    weighted = constant("weights").at(i) * p.at(j)
    sensitivity = weighted * constant("alphas").at(i)
    # Row j of derivatives is d share[k] / d price[j].
    deriv = map_sequence(
        constant("products"),
        item="k",
        value_expr=total("i", sensitivity * (p.at(k) - choose(j == k, 1.0, 0.0))),
    )
    price = arg("prices")
    margin = price.at(k) - arg("costs").at(k)
    own = constant("owners")
    gradient = field("share") + total(
        "k", choose(own.at(j) == own.at(k), margin * field("derivatives").at(k), 0.0)
    )
    inputs = {
        "prob": T.sequence(VECTOR),
        "prices": VECTOR,
        "costs": VECTOR,
    }
    measure = [
        assign("share", total("i", weighted)),
        assign("derivatives", deriv),
        assign("surplus", reduce("sum", arg("benefits"))),
        assign("outside", total("i", constant("weights").at(i) * p.at(len(owners)))),
    ]
    effects = [
        assign("profit", field("share") * (price.at(j) - arg("costs").at(j))),
        assign("gradient", gradient),
    ]
    if invert:
        # At fixed prices changing the intercept changes mean utility one for one.
        inputs.update(quality=VECTOR, target=VECTOR)
        # At the same observed prices solve the owner's pricing equations
        # for marginal costs. This is one Jacobi step on the markup system.
        effects.append(
            assign(
                "next_cost", arg("costs").at(j) + gradient / field("derivatives").at(j)
            )
        )
        update = (
            arg("quality").at(j)
            + expr("log", arg("target").at(j))
            - expr("log", field("share"))
        )
    else:
        # Divide the own-firm profit gradient by the positive logit scale.
        update = price.at(j) + gradient / total("i", sensitivity)
    effects.append(assign("update", update))
    fields = {
        k: state_field(T.number(), 0.0)
        for k in ("share", "profit", "gradient", "update", "surplus", "outside")
    }
    fields["derivatives"] = state_field(VECTOR, [])
    if invert:
        fields["next_cost"] = state_field(T.number(), 0.0)
    return Machine(
        "Product",
        dict(
            owners=list(owners),
            products=list(range(len(owners))),
            buyers=list(range(len(types))),
            weights=[t.weight for t in types],
            alphas=[t.alpha for t in types],
        ),
        fields,
        {
            "measure": Command(
                dict(prob=T.sequence(VECTOR), benefits=VECTOR), tuple(measure)
            ),
            "evaluate": Command(inputs, tuple(effects)),
        },
        {k: field(k) for k in fields},
    )


@dataclass(frozen=True)
class BuyerType:
    weight: float
    alpha: float
    taste: tuple[float, ...]


@dataclass(frozen=True)
class ProductMarket:
    """A finite distribution of tastes with utility quality + taste − alpha × price."""

    quality: tuple[float, ...]
    costs: tuple[float, ...]
    owners: tuple[int, ...]
    types: tuple[BuyerType, ...]

    def problem(self, *, prices=None, shares=None):
        """Solve prices, or infer quality and costs from prices and inside shares."""
        n = len(self.owners)

        def vector(xs):
            if len(xs) != n or any(
                type(x) not in (float, int) or not math.isfinite(x) for x in xs
            ):
                raise ValueError("Expected one finite number per product")
            return list(map(float, xs))

        if not n or any(type(x) is not int for x in self.owners):
            raise ValueError("Specify integer firm IDs for each product")
        if (
            not self.types
            or any(
                not (
                    math.isfinite(t.alpha)
                    and t.alpha > 0
                    and math.isfinite(t.weight)
                    and t.weight > 0
                )
                for t in self.types
            )
            or not math.isclose(sum(t.weight for t in self.types), 1.0, rel_tol=1e-12)
        ):
            raise ValueError(
                "Positive price sensitivities and positive weights summing to one required"
            )
        nodes = [
            dict(alpha=float(t.alpha), weight=float(t.weight), taste=vector(t.taste))
            for t in self.types
        ]
        invert = shares is not None
        if invert and prices is None:
            raise ValueError("Share inversion needs observed prices")
        costs = vector(prices) if invert else vector(self.costs)
        params = dict(
            prices=vector(prices) if prices is not None else [c + 1.0 for c in costs],
            quality=[0.0] * n if invert else vector(self.quality),
            costs=costs,
        )
        if invert:
            params["target"] = vector(shares)
            if min(shares) <= 0 or sum(shares) >= 1.0:
                raise ValueError("All inside and outside shares must be positive")
        product = sellers(self.owners, self.types, invert)
        offer = dict(
            prices=Param("prices"),
            costs=Param("costs"),
            prob=Views("buyers", "prob"),
        )
        if invert:
            offer.update(target=Param("target"), quality=Param("quality"))
        s = Simulation(
            {
                "buyers": Population(buyers(n), members=nodes),
                "products": Population(product, n=n),
            },
            [
                Each(
                    "buyers",
                    "choose",
                    dict(
                        prices=Param("prices"),
                        quality=Param("quality"),
                        alpha=Member("alpha"),
                        taste=Member("taste"),
                        weight=Member("weight"),
                    ),
                ),
                Each(
                    "products",
                    "measure",
                    dict(
                        prob=Views("buyers", "prob"),
                        benefits=Views("buyers", "benefit"),
                    ),
                ),
                Each("products", "evaluate", offer),
            ],
            parameters=params,
            max_rounds=1,
            history=False,
            record={
                k: (
                    View("products", k, index=0)
                    if k in ("outside", "surplus")
                    else Views("products", k)
                )
                for k in product.view
            },
        )
        return Equilibrium(
            s,
            updates=(
                (
                    FixedPoint("quality", "update", rate=1.0),
                    FixedPoint("costs", "next_cost", rate=1.0),
                )
                if invert
                else (FixedPoint("prices", "update", rate=0.75),)
            ),
            convergence=Regret(residual_tolerance=1e-11, max_iterations=500),
            report=("share", "profit", "gradient", "derivatives", "outside", "surplus"),
        )


def example():
    # Three quadrature nodes with perfectly correlated price and quality tastes.
    return ProductMarket(
        quality=(1.6, 1.9, 2.3),
        costs=(0.5, 0.7, 1.0),
        owners=(0, 1, 2),
        types=(
            BuyerType(0.25, 0.6, (-0.3, 0.0, 0.3)),
            BuyerType(0.5, 1.0, (0.0, 0.0, 0.0)),
            BuyerType(0.25, 1.4, (0.3, 0.0, -0.3)),
        ),
    )


def experiment(market, merged_owners, root=None):
    """Generate observations, hide quality and costs, recover both and change ownership."""

    def run(name, problem):
        fit = problem.solve()
        row = fit.rows["solutions"][0]
        if root is not None:
            root.mkdir(parents=True, exist_ok=True)
            (root / f"{name}_problem.json").write_text(problem.to_json())
            (root / f"{name}_results.json").write_text(fit.to_json())
        if not row["converged"]:
            raise RuntimeError(f"{name} stopped with {row['status']}")
        return dict(
            prices=row["parameters"]["prices"],
            quality=row["parameters"]["quality"],
            costs=row["parameters"]["costs"],
            iterations=row["iterations"],
            residual=row["residual"],
            **{k: vs[0] for k, vs in row["report"].items()},
        )

    baseline = run("baseline", market.problem())
    observed = replace(market, quality=(), costs=())
    recovered = run(
        "inversion",
        observed.problem(prices=baseline["prices"], shares=baseline["share"]),
    )
    merged = replace(
        observed,
        quality=tuple(recovered["quality"]),
        costs=tuple(recovered["costs"]),
        owners=merged_owners,
    )
    after = run("merger", merged.problem(prices=baseline["prices"]))
    return dict(baseline=baseline, inversion=recovered, merger=after)


if __name__ == "__main__":
    root = Path("artifacts/equilibrium/products")
    summary = experiment(example(), (0, 0, 2), root)
    (root / "summary.json").write_text(json.dumps(summary, indent=2))
    for name, row in summary.items():
        print(name, row)
