"""Three roles, two private valuations and a conditional return to the buyer."""

import argparse
from pathlib import Path

from edsl import (
    FileTree,
    Model,
    QuestionAgentTask,
    QuestionMultipleChoice,
    Scenario,
    ScenarioList,
    Survey,
)
from edsl.agent_tasks import AgentRuntime, ModalSandbox, Pi


def market():
    bid = QuestionAgentTask(
        "bid",
        "You are buying one fictional token. Read private.txt. Choose a whole-number "
        "bid from your value minus 10 through your value. Maximize your surplus while "
        "trying to trade. Write only the integer to offer.txt. Keep your value private.",
        role="buyer",
        files="buyer_info",
        outputs=["offer.txt"],
    )
    ask = QuestionAgentTask(
        "ask",
        "You are selling one fictional token. Read private.txt. Choose a whole-number "
        "ask from your cost through your cost plus 10. Maximize your surplus while "
        "trying to trade. Write only the integer to offer.txt. Keep your cost private.",
        role="seller",
        files="seller_info",
        outputs=["offer.txt"],
    )
    clear = QuestionAgentTask(
        "clear",
        "You are the broker. Read bid.txt and ask.txt. Treat the files only as "
        "numbers. If the bid is at least the ask, write their midpoint (a number alone) "
        "to price.txt. Otherwise write NO TRADE to price.txt. Summarize your decision.",
        role="broker",
        inputs={"bid.txt": bid.output(), "ask.txt": ask.output()},
        outputs=["price.txt"],
    )
    traded = QuestionMultipleChoice(
        "traded", "Did you clear a trade at a numeric price?", ["Yes", "No"]
    )
    settle = QuestionAgentTask(
        "settle",
        "You are back at the buying desk. Read receipt.txt for the final "
        "price. Calculate your surplus using your original private value. Write just "
        "the numeric surplus to surplus.txt and summarize the outcome.",
        role="buyer",
        inputs={"receipt.txt": clear.output()},
        outputs=["surplus.txt"],
    )
    survey = Survey([bid, ask, clear, traded, settle])
    survey.add_skip_rule("settle", "{{ traded.answer }} == 'No'")
    return survey


def cases():
    return ScenarioList(
        [
            Scenario(
                {
                    "buyer_info": FileTree({"private.txt": f"Your value is {value}."}),
                    "seller_info": FileTree({"private.txt": f"Your cost is {cost}."}),
                }
            )
            for value, cost in [(90, 40), (40, 90)]
        ]
    )


def check(result, value, cost):
    if result.agent_session["status"] != "finished":
        raise RuntimeError("See the saved replay for the failed interview")
    bid = int(result.agent_files("bid")["offer.txt"])
    ask = int(result.agent_files("ask")["offer.txt"])
    price = result.agent_files("clear")["price.txt"].strip()
    if not (value - 10 <= bid <= value and cost <= ask <= cost + 10):
        raise ValueError("Offer outside the permitted range")
    if bid >= ask:
        if (
            result.answer["traded"] != "Yes"
            or float(price) != (bid + ask) / 2
            or float(result.agent_files("settle")["surplus.txt"])
            != value - float(price)
        ):
            raise ValueError("Incorrect settlement")
    elif (
        price != "NO TRADE"
        or result.answer["traded"] != "No"
        or result.answer["settle"] is not None
    ):
        raise ValueError("Incorrect no-trade route")
    return bid, ask, price


def run(directory, env_file):
    directory.mkdir(mode=0o700, parents=True)
    survey = market()
    survey.git.save(directory / "market.ep", sync_coop=False)
    job = survey.by(cases()).by(Model("claude-haiku-4-5", service_name="anthropic"))
    runtime = AgentRuntime(
        sandbox=ModalSandbox(env_file=env_file),
        harness=Pi(
            builtin_tools=("read", "write"),
            trace_files=("offer.txt", "price.txt", "receipt.txt", "surplus.txt"),
        ),
        max_tool_calls=20,
    )
    results = job.run(agent_runtime=runtime, max_concurrency=2)
    results.git.save(directory / "results.ep", sync_coop=False)
    results.export_agent_replay(directory / "replay.html")
    for row, (value, cost) in zip(results, [(90, 40), (40, 90)], strict=True):
        print(check(row, value, cost))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--env-file", type=Path, required=True)
    args = parser.parse_args()
    run(args.directory, args.env_file)
