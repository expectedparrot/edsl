"""Small, analytically checkable games using the general equilibrium API."""

from edsl.sharedstate import (
    FixedPoint,
    BestResponse,
    Call,
    Command,
    Each,
    Equilibrium,
    Machine,
    Param,
    Population,
    Regret,
    Simulation,
    StateType as T,
    View,
    Views,
    arg,
    assign,
    choose,
    current_value,
    field,
    reduce,
    state_field,
)


def routes(n=6):
    """Two parallel roads. A trip costs the number of users plus any toll."""
    flow = reduce("sum", arg("route"))
    cost = choose(
        arg("route").at(current_value("index")) == 1.0,
        flow + arg("toll"),
        arg("route").length() - flow,
    )
    driver = Machine(
        "Driver",
        {},
        {"payoff": state_field(T.number(), 0.0)},
        {
            "travel": Command(
                {"route": T.sequence(T.number()), "toll": T.number()},
                (assign("payoff", cost * -1.0),),
            )
        },
        {"payoff": field("payoff")},
    )
    simulation = Simulation(
        {"drivers": Population(driver, n=n)},
        [Each("drivers", "travel", {"route": Param("route"), "toll": Param("toll")})],
        max_rounds=1,
        parameters={"route": [0.0] * n, "toll": 0.0},
        record={"payoff": Views("drivers", "payoff")},
    )
    return Equilibrium(
        simulation,
        strategies=tuple(
            BestResponse(f"driver_{i}", "payoff", {"route": [0.0, 1.0]}, member=i)
            for i in range(n)
        ),
    )


def inventory():
    """A seller stocks to meet demand. Expected shortages deter shoppers."""
    # q is the quantity stocked. If demand is expected to exceed q, the
    # expected shortfall reduces actual demand by half that amount.
    short = arg("forecast") - arg("stock")
    demand = arg("potential") - choose(short > 0.0, short * 0.5, 0.0)
    sales = choose(demand < arg("stock"), demand, arg("stock"))
    keys = ["potential", "stock", "forecast"]
    shop = Machine(
        "Shop",
        {},
        {k: state_field(T.number(), 0.0) for k in ("profit", "demand")},
        {
            "sell": Command(
                {k: T.number() for k in keys},
                (
                    assign("profit", sales * 2.0 - arg("stock")),
                    assign("demand", demand),
                ),
            )
        },
        {k: field(k) for k in ("profit", "demand")},
    )
    simulation = Simulation(
        {"shop": shop},
        [Call("shop", "sell", {k: Param(k) for k in keys})],
        max_rounds=1,
        parameters=dict(potential=8.0, stock=4.0, forecast=0.0),
        record={k: View("shop", k) for k in ("profit", "demand")},
    )
    return Equilibrium(
        simulation,
        strategies=(
            BestResponse("seller", "profit", {"stock": [4.0, 6.0, 8.0, 10.0]}),
        ),
        updates=(FixedPoint("forecast", "demand", rate=0.75),),
        convergence=Regret(residual_tolerance=1e-5),
    )
