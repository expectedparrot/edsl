"""A live EDSL decision against Tit for Tat, with simultaneous play and scoring."""

from edsl import Model, QuestionMultipleChoice
from edsl.sharedstate import (
    Ask,
    Call,
    Command,
    Machine,
    Parallel,
    Simulation,
    StateType,
    View,
    arg,
    assign,
    choose,
    field,
    state_field,
)


def player():
    move = StateType.choice(["C", "D"])
    scored = choose(
        field("move") == "C",
        choose(arg("other") == "C", 3, 0),
        choose(arg("other") == "C", 5, 1),
    )
    return Machine(
        name="Player",
        constants={},
        fields={
            "move": state_field(move, "C"),
            "history": state_field(StateType.text(), ""),
            "points": state_field(StateType.integer(), 0),
        },
        commands={
            "play": Command({"action": move}, (assign("move", arg("action")),)),
            "score": Command(
                {"other": move},
                (
                    assign("points", field("points") + scored),
                    assign("history", field("history") + field("move")),
                ),
            ),
        },
        view={key: field(key) for key in ("move", "history", "points")},
    )


def match(model, turns=10):
    move = QuestionMultipleChoice(
        question_name="move",
        question_text=(
            "Play the iterated Prisoner's Dilemma. Maximize your total points. "
            "Mutual C earns 3 each, mutual D earns 1 each. A lone D earns 5 and C gets 0. "
            "Your moves so far [{{ own }}]. Opponent moves [{{ other }}]. "
            "Moves are oldest first. Empty histories mean the first turn. What do you play?"
        ),
        question_options=["C", "D"],
        include_comment=False,
    )
    return Simulation(
        machines={"llm": player(), "tft": player()},
        schedule=[
            Parallel(
                [
                    Ask(
                        move.by(model),
                        scenario={
                            "own": View("llm", "history"),
                            "other": View("tft", "history"),
                        },
                        then=Call("llm", "play", {"action": move.answer}),
                    ),
                    # The initial move is C. Subsequent turns copy the last observed move.
                    Call("tft", "play", {"action": View("llm", "move")}),
                ]
            ),
            Parallel(
                [
                    Call("llm", "score", {"other": View("tft", "move")}),
                    Call("tft", "score", {"other": View("llm", "move")}),
                ]
            ),
        ],
        max_rounds=turns,
    )


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--ollama", help="Local model tag. Defaults to a scripted defector."
    )
    parser.add_argument("--turns", type=int, default=10)
    parser.add_argument("--backend", choices=["python", "rust"], default="python")
    args = parser.parse_args()
    model = (
        Model(
            args.ollama, service_name="ollama", temperature=0, reasoning_effort="none"
        )
        if args.ollama
        else Model("test", canned_response="D")
    )
    plan = match(model, args.turns)
    result = plan.run(backend=args.backend)
    print(result.rows["runs"][0])
    assert plan.run(replay=result).rows == result.rows
