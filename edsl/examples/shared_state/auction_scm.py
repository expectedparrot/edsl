"""From a verbal hypothesis to a compiled auction experiment and fitted SCM.

Run with python -m edsl.examples.shared_state.auction_scm. With --ollama TAG
a local model proposes the graph and supplies private bidder strategies.
With --paper PDF, re-estimate equations on the plotted data from arXiv v2.
"""

import argparse
import csv
import json
from pathlib import Path

from edsl import Model, QuestionNumerical
from edsl.sharedstate import (
    Ask,
    Call,
    Command,
    Complete,
    Hypothesis,
    Machine,
    Param,
    Simulation,
    StateType as T,
    View,
    arg,
    assign,
    choose,
    field,
    state_field,
)

LEVELS = list(range(50, 351, 50))
BUDGETS = ["budget1", "budget2", "budget3"]


def hypothesis():
    # Specify what can be changed and what to observe. The hypothesis does
    # not tell the auctioneer which bidder matters, or what price to return.
    return Hypothesis(
        "Larger private budgets for each of the three bidders raise the final price of a painting in an ascending auction.",
        vary={name: LEVELS for name in BUDGETS},
        measure=["final_price"],
    )


def strategies(model):
    """Elicit one private exit policy for each of 3 seats x 7 budgets."""
    question = QuestionNumerical(
        question_name="ceiling",
        question_text=(
            "You are bidder {{ seat }} of three competing for a painting. "
            "Your private value and hard spending limit is USD {{ budget }}. "
            "The clock starts at $50 and ticks up one dollar while multiple buyers stay. "
            "A sole remaining buyer pays the clock price. Ties at exit are drawn randomly. "
            "You earn your value minus the price if you win, zero if you lose. "
            "Set your final acceptable clock price in whole dollars from 50 up to your limit."
        ),
        min_value=50,
        max_value=350,
        include_comment=False,
    )
    decision = Machine(
        "Decision",
        {},
        {"limit": state_field(T.number(), 50)},
        {
            "set_limit": Command(
                {"answer": T.number(), "budget": T.integer()},
                (
                    assign(
                        "limit",
                        choose(
                            arg("answer") <= arg("budget"), arg("answer"), arg("budget")
                        ),
                    ),
                ),
            )
        },
        {"limit": field("limit")},
    )
    return Simulation(
        machines={"buyer": decision},
        schedule=[
            Ask(
                question.by(model),
                scenario={"budget": Param("budget"), "seat": Param("seat")},
                then=Call(
                    "buyer",
                    "set_limit",
                    {"answer": question.answer, "budget": Param("budget")},
                ),
            )
        ],
        axes={"seat": [1, 2, 3], "budget": LEVELS},
        max_rounds=1,
        history=False,
        record={"limit": View("buyer", "limit")},
    )


def auction(policies=None):
    # A bidder sees its own budget and the clock only. Policies are fixed
    # before crossing the budgets. Reusing a policy assumes no adaptation to
    # rivals. In the baseline a bidder stays up to its private value.
    machines, schedule = {}, []
    for i, name in enumerate(BUDGETS, 1):
        bidder = f"bidder{i}"
        limit = arg("budget")
        if policies is not None:
            for level in LEVELS:
                limit = choose(arg("budget") == level, policies[i, level], limit)
        machines[bidder] = Machine(
            "Bidder" + str(i),
            {},
            {"stay": state_field(T.integer(), 1)},
            {
                "decide": Command(
                    {"budget": T.integer(), "price": T.integer()},
                    (assign("stay", choose(limit > arg("price"), 1, 0)),),
                )
            },
            {"stay": field("stay")},
        )
        schedule.append(
            Call(
                bidder,
                "decide",
                {"budget": Param(name), "price": View("clock", "price")},
            )
        )

    # The clock sees only three stay/exit decisions. At a tie, the last
    # common price stands. We measure price only, so no winner draw is needed.
    seats = list(machines)
    continuing = arg(seats[0]) + arg(seats[1]) + arg(seats[2])
    machines["clock"] = Machine(
        "Clock",
        {},
        {
            "price": state_field(T.integer(), 50),
            "closed": state_field(T.boolean(), False),
        },
        {
            "tick": Command(
                {s: T.integer() for s in seats},
                (
                    assign("closed", continuing < 2),
                    assign("price", field("price") + choose(continuing >= 2, 1, 0)),
                ),
            )
        },
        {"price": field("price")},
        complete_when=field("closed"),
    )
    schedule.append(Call("clock", "tick", {s: View(s, "stay") for s in seats}))
    return Simulation(
        machines=machines,
        parameters=dict.fromkeys(BUDGETS, 50),
        schedule=schedule,
        max_rounds=301,
        until=Complete("clock"),
        history=False,
        record={"final_price": View("clock", "price")},
    )


def write_rows(path, rows):
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def compare_paper(scm, pdf, root):
    from .auction_figure import extract

    rows = extract(pdf)
    write_rows(root / "figure.csv", rows)
    # The plotted sample omits capped auctions. A raw observation table is
    # an explicit choice, since a SimulationResults fit expects a full grid.
    fit = scm.fit(rows)
    (root / "figure_fit.json").write_text(fit.to_json())
    # "second" is a deterministic summary of budgets. Fit a separate
    # predictive equation. It is not a fourth independent manipulation.
    benchmark = Hypothesis(
        "The second-highest budget predicts the closing price.",
        vary={"second": LEVELS},
        measure=["final_price"],
    ).scm({"final_price": {"second": "positive"}})
    simple = benchmark.fit(rows)
    (root / "theory_fit.json").write_text(simple.to_json())
    scores = {}
    for name in ("second", "direct", "assisted"):
        losses = [
            (r[name] - r["final_price"]) ** 2 for r in rows if r[name] is not None
        ]
        scores[name] = dict(n=len(losses), mse=sum(losses) / len(losses))
    print("Figure A.9", simple.equations)
    print("Figure A.10", scores)
    (root / "scores.json").write_text(json.dumps(scores, indent=2))


def experiment(scm, root, name, policies=None):
    plan = scm.design(auction(policies))
    (root / f"{name}_plan.json").write_text(plan.to_json())
    results = plan.run(backend="rust")
    if any(r["stop_reason"] != "until" for r in results.rows["runs"]):
        raise ValueError("Auction clock did not close")
    (root / f"{name}_runs.json").write_text(results.to_json())
    fitted = scm.fit(results)
    (root / f"{name}_fit.json").write_text(fitted.to_json())
    print(name, fitted.n, fitted.equations)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--paper", type=Path)
    parser.add_argument("--ollama")
    parser.add_argument("--output", default=Path("artifacts/auction-scm"), type=Path)
    args = parser.parse_args()
    root = args.output
    root.mkdir(parents=True, exist_ok=True)
    h = hypothesis()
    # Keep a human specification independent of any generated proposal.
    scm = h.scm({"final_price": dict.fromkeys(BUDGETS, "positive")})
    (root / "scm.json").write_text(scm.to_json())
    (root / "scm.dot").write_text(scm.to_dot())
    if args.paper:
        compare_paper(scm, args.paper, root)
    experiment(scm, root, "clock")
    if args.ollama:
        model = Model(
            args.ollama, service_name="ollama", temperature=0, reasoning_effort="none"
        )
        proposal = h.propose(model)
        (root / "proposal.json").write_text(proposal.to_json())
        if proposal.paths != scm.paths:
            raise ValueError(
                "Review proposal.json against the prespecified paths before proceeding"
            )
        plan = strategies(model)
        (root / "strategy_plan.json").write_text(plan.to_json())
        result = plan.run(backend="rust")
        (root / "strategy_runs.json").write_text(result.to_json())
        policies = {
            (r["param.seat"], r["param.budget"]): r["limit"]
            for r in result.rows["runs"]
        }
        print("Exit policies", policies)
        experiment(proposal, root, "model", policies)


if __name__ == "__main__":
    main()
