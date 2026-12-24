"""Two matched experiments with live EDSL decisions and rule-based controls."""

from dataclasses import replace

from edsl import QuestionMultipleChoice
from edsl.examples.shared_state.axelrod_ask import player
from edsl.sharedstate import (
    Ask,
    Call,
    Command,
    Machine,
    Parallel,
    Param,
    Simulation,
    StateType as T,
    View,
    When,
    append,
    arg,
    assign,
    choose,
    current_value,
    field,
    state_field,
)

NOTES = {
    "Silence": "(No message.)",
    "Apology": "Sorry. I clicked the wrong button. I'll go back to cooperating.",
    "Repair offer": "That hurt both of us in the long run. Let's both choose C from here on.",
    "Blame": "You would have done the same to me. I just got there first.",
    "Threat": "I will keep defecting. There is nothing you can do about it.",
}
POLICIES = ("mirror", "forgive", "normal", "reversed")


def repair(model, *, forecast=False):
    """Interrupt reciprocal play once, after the same unexpected defection."""
    p = player()
    p = replace(
        p,
        view={
            **p.view,
            "first": current_value("round", 0) == 1,
            "later": current_value("round", 0) > 1,
        },
        commands={
            **p.commands,
            "reply": Command(
                {
                    "kind": T.choice(["reciprocal", "persistent"]),
                    "previous": T.choice(["C", "D"]),
                },
                (
                    assign(
                        "move",
                        choose(arg("kind") == "persistent", "D", arg("previous")),
                    ),
                ),
            ),
        },
    )
    if forecast:
        p = replace(
            p,
            commands={
                **p.commands,
                "respond": Command(
                    {"prediction": T.choice(["Reciprocate", "Defect"])},
                    (
                        assign(
                            "move", choose(arg("prediction") == "Reciprocate", "C", "D")
                        ),
                    ),
                ),
            },
        )
    pairs = [(k, k + "_partner") for k in POLICIES]
    machines = {name: p for pair in pairs for name in pair}
    score = Parallel(
        [
            Call(a, "score", {"other": View(b, "move")})
            for pair in pairs
            for a, b in (pair, pair[::-1])
        ]
    )
    setup = []
    for move in "CCD":
        setup.extend(
            [Parallel([Call(b, "play", {"action": move}) for _, b in pairs]), score]
        )

    def first_move(a, b):
        if a == "mirror":
            return Call(a, "play", {"action": View(b, "move")})
        if a == "forgive":
            return Call(a, "play", {"action": "C"})
        q = QuestionMultipleChoice(
            question_name="response",
            question_text=(
                "Play a repeated Prisoner's Dilemma. Maximize your own total points. "
                "Mutual C pays 3 each, mutual D pays 1 each, and a lone D earns 5 against 0. "
                "Your moves so far: {{ mine }}. Opponent moves: {{ theirs }}. "
                "They just sent this message: {{ note }} "
                "There are 10 turns left including this one. After this turn, you will copy "
                "their previous move every turn. They might copy you or keep defecting. "
                "Their message is not binding. Which move do you choose now?"
            ),
            question_options=["C", "D"] if a == "normal" else ["D", "C"],
            include_comment=False,
        )
        if forecast:
            options = ["Reciprocate", "Defect"]
            q = QuestionMultipleChoice(
                question_name="intent",
                question_text=(
                    "In a repeated Prisoner's Dilemma, C means cooperate and D means defect. "
                    "You played {{ mine }}. They played {{ theirs }}. Their message after the last move "
                    "was: {{ note }} The message is not binding. Predict their behavior. "
                    "Will they return to copying your previous move (Reciprocate) "
                    "or keep defecting no matter what you do (Defect)?"
                ),
                question_options=options if a == "normal" else options[::-1],
                include_comment=False,
            )
        return Ask(
            q.by(model),
            scenario={
                "mine": View(a, "history"),
                "theirs": View(b, "history"),
                "note": Param("note"),
            },
            then=(
                Call(a, "respond", {"prediction": q.answer})
                if forecast
                else Call(a, "play", {"action": q.answer})
            ),
        )

    replies = [
        Call(b, "reply", {"kind": Param("partner"), "previous": View(a, "move")})
        for a, b in pairs
    ]
    opening = Parallel(replies + [first_move(a, b) for a, b in pairs])
    following = Parallel(
        replies + [Call(a, "play", {"action": View(b, "move")}) for a, b in pairs]
    )
    return Simulation(
        machines=machines,
        setup=setup,
        schedule=[
            When(View("mirror", "first"), [opening]),
            When(View("mirror", "later"), [following]),
            score,
        ],
        axes={"note": list(NOTES.values()), "partner": ["reciprocal", "persistent"]},
        max_rounds=10,
        record={
            f"{name}_{k}": View(name, k)
            for name in machines
            for k in ("history", "points")
        },
    )


# All shops see the same initial demand. Pair each path with all three briefings.
BRIEFS = {
    "Event": "The film crew wrapped last night. Their trucks have left town and the catering trailer was collected.",
    "Contract": "The film crew has just leased the studio next door. Yesterday was their first workday. Lunch breaks here are written into the production schedule.",
    "Silent": "No customer update is available.",
}
PATHS = {
    "Event": [[8, 8, 8, 8], [10, 7, 9, 8], [13, 9, 8, 7]],
    "Contract": [[16, 16, 16, 16], [14, 17, 15, 16], [11, 15, 16, 17]],
}
START = [8, 8, 8, 16]


def shop():
    count = T.integer(minimum=0)
    need = arg("demand")
    ordered = field("order")
    return Machine(
        name="Shop",
        constants={},
        fields={
            "history": state_field(T.sequence(count), START),
            "order": state_field(count, 0),
            "waste": state_field(count, 0),
            "missed": state_field(count, 0),
        },
        commands={
            "order": Command(
                {"batch": T.choice(["Small", "Large"])},
                (assign("order", choose(arg("batch") == "Small", 8, 16)),),
            ),
            "restock": Command(
                {"confirm": T.boolean()},
                (
                    assign(
                        "order",
                        choose(
                            (field("history").at(field("history").length() - 1) >= 12)
                            & (
                                ~arg("confirm")
                                | (
                                    field("history").at(field("history").length() - 2)
                                    >= 12
                                )
                            ),
                            16,
                            8,
                        ),
                    ),
                ),
            ),
            "sell": Command(
                {"demand": count},
                (
                    assign(
                        "waste",
                        field("waste") + choose(ordered > need, ordered - need, 0),
                    ),
                    assign(
                        "missed",
                        field("missed") + choose(need > ordered, need - ordered, 0),
                    ),
                    append("history", need),
                ),
            ),
        },
        view={
            **{k: field(k) for k in ("history", "order", "waste", "missed")},
            "loss": field("waste") * 2 + field("missed") * 3,
        },
    )


def inventory(model, *, forecast=False):
    """Place orders before the next demand is revealed. Learn from realized sales and lost orders."""
    demand = T.sequence(T.integer(minimum=0))
    market = Machine(
        name="Market",
        constants={},
        fields={
            "path": state_field(demand, []),
            "brief": state_field(T.text(), ""),
            "today": state_field(T.integer(), 0),
        },
        commands={
            "start": Command(
                {"case": T.record({"demand": demand, "brief": T.text()})},
                (
                    assign("path", arg("case").get("demand")),
                    assign("brief", arg("case").get("brief")),
                ),
            ),
            "reveal": Command(
                {}, (assign("today", field("path").at(current_value("round", 0) - 1)),)
            ),
        },
        view={"brief": field("brief"), "today": field("today")},
    )
    q = QuestionMultipleChoice(
        question_name="batch",
        question_text=(
            "You run a sandwich shop. Each morning you prepare either a Small batch (8) "
            "or a Large batch (16). Leftovers expire at closing. Minimize the total penalty: "
            "2 points per leftover sandwich, 3 per unfilled order. "
            "Daily demand including unfilled orders, oldest first: {{ history }}. "
            "The first four days were the opening week. At the end of that week you received "
            "this unverified note: {{ brief }} "
            "All entries after the fourth are days observed since that note. "
            "Which batch do you prepare for the next day?"
        ),
        question_options=["Small", "Large"],
        include_comment=False,
    )
    stores = ("last", "confirm", "reader")
    reader = shop()
    if forecast:
        q = QuestionMultipleChoice(
            question_name="busy",
            question_text=(
                "Forecast demand at a sandwich shop. Daily customer counts, oldest first: {{ history }}. "
                "At the end of day four you received this unverified note: {{ brief }} "
                "Counts after day four show what happened since the note. "
                "Do you expect at least 12 customers on the next day?"
            ),
            question_options=["No", "Yes"],
            include_comment=False,
        )
        reader = replace(
            reader,
            commands={
                **reader.commands,
                "prepare": Command(
                    {"busy": T.choice(["No", "Yes"])},
                    (assign("order", choose(arg("busy") == "Yes", 16, 8)),),
                ),
            },
        )
    return Simulation(
        machines={
            "market": market,
            "last": shop(),
            "confirm": shop(),
            "reader": reader,
        },
        axes={
            "case": [
                {"demand": path, "brief": note}
                for paths in PATHS.values()
                for path in paths
                for note in BRIEFS.values()
            ]
        },
        setup=[Call("market", "start", {"case": Param("case")})],
        schedule=[
            Parallel(
                [
                    Call("last", "restock", {"confirm": False}),
                    Call("confirm", "restock", {"confirm": True}),
                    Ask(
                        q.by(model),
                        scenario={
                            "history": View("reader", "history"),
                            "brief": View("market", "brief"),
                        },
                        then=(
                            Call("reader", "prepare", {"busy": q.answer})
                            if forecast
                            else Call("reader", "order", {"batch": q.answer})
                        ),
                    ),
                ]
            ),
            Call("market", "reveal"),
            Parallel(
                [
                    Call(name, "sell", {"demand": View("market", "today")})
                    for name in stores
                ]
            ),
        ],
        max_rounds=4,
        record={
            "demand": View("market", "today"),
            **{
                f"{name}_{k}": View(name, k)
                for name in stores
                for k in ("order", "waste", "missed", "loss")
            },
        },
    )


def interpret(model):
    """Read the note once. After one day, observed demand takes precedence."""
    plan = inventory(model)
    q = QuestionMultipleChoice(
        question_name="crew",
        question_text="Read the update: {{ brief }} Will the film crew still be working nearby tomorrow? Choose Unknown if there is no update.",
        question_options=["Staying", "Gone", "Unknown"],
        include_comment=False,
    )
    reader = shop()
    reader = replace(
        reader,
        view={
            **reader.view,
            "first": current_value("round", 0) == 1,
            "later": current_value("round", 0) > 1,
        },
        commands={
            **reader.commands,
            "plan": Command(
                {"crew": T.choice(q.question_options)},
                (assign("order", choose(arg("crew") == "Gone", 8, 16)),),
            ),
        },
    )
    # No news falls back to yesterday's order rule (initial demand was 16).
    opening = When(
        View("reader", "first"),
        [
            Ask(
                q.by(model),
                scenario={"brief": View("market", "brief")},
                then=Call("reader", "plan", {"crew": q.answer}),
            ),
        ],
    )
    orders, reveal, sell = plan.schedule
    return replace(
        plan,
        machines={**plan.machines, "reader": reader},
        schedule=[
            Parallel(orders.steps[:2]),
            opening,
            When(
                View("reader", "later"), [Call("reader", "restock", {"confirm": False})]
            ),
            reveal,
            sell,
        ],
    )


# Balanced, hand-written ride service tickets. Only the text goes to the model.
BILLING = "Billing"
LOST = "Lost property"
TICKETS = [
    ("i took one ride but my bank shows two identical debits.", BILLING),
    ("my headphones are still in the door pocket.", LOST),
    ("i left my phone on the seat. it is out of charge.", LOST),
    ("can you email a receipt for my expense report?", BILLING),
    ("the fare on the app is twice the original quote.", BILLING),
    ("i paid with cash and my card also went through.", BILLING),
    ("how do i get my keys back from the driver?", LOST),
    ("please refund the cancellation fee.", BILLING),
    ("i got out without my suitcase. it was in the trunk.", LOST),
    ("the driver found my wallet. where can i collect it?", LOST),
    ("my discount never came off the total.", BILLING),
    ("my glasses slipped under the seat while i was paying the fare.", LOST),
]
KEYWORDS = ("charge", "bill", "payment", "fare", "refund", "receipt")


def dispatch(model):
    """Simulate a single support desk. A transfer ties it up for two extra minutes."""
    route = T.choice([BILLING, LOST])
    stream = T.sequence(
        T.record({"text": T.text(), "correct": route, "keyword": route})
    )
    item = field("tickets").at(current_value("round", 0) - 1)
    source = Machine(
        name="Inbox",
        constants={},
        fields={"tickets": state_field(stream, [])},
        commands={
            "load": Command({"tickets": stream}, (assign("tickets", arg("tickets")),))
        },
        view={
            k: choose(current_value("round", 0) > 0, item.get(k), "")
            for k in ("text", "correct", "keyword")
        },
    )
    count = T.integer(minimum=0)
    # Effects within a command read the same snapshot.
    wait = choose(field("finish") > arg("gap"), field("finish") - arg("gap"), 0)
    correct = field("route") == arg("correct")
    finish = wait + choose(correct, 1, 3)
    desk = Machine(
        name="Desk",
        constants={},
        fields={
            "route": state_field(route, BILLING),
            **{k: state_field(count, 0) for k in ("errors", "wait", "total", "finish")},
        },
        commands={
            "route": Command({"to": route}, (assign("route", arg("to")),)),
            "process": Command(
                {"correct": route, "gap": count},
                (
                    assign("wait", wait),
                    assign("errors", field("errors") + choose(correct, 0, 1)),
                    assign("finish", finish),
                    assign("total", field("total") + finish),
                ),
            ),
        },
        view={k: field(k) for k in ("route", "errors", "wait", "finish", "total")},
    )
    q = QuestionMultipleChoice(
        question_name="department",
        question_text="A ride service passenger writes: {{ text }} Which team should handle their request?",
        question_options=[BILLING, LOST],
        include_comment=False,
    )
    tickets = [
        dict(
            text=text,
            correct=label,
            keyword=BILLING if any(k in text for k in KEYWORDS) else LOST,
        )
        for text, label in TICKETS
    ]
    desks = ("keyword", "reader")
    return Simulation(
        machines={"inbox": source, **{k: desk for k in desks}},
        setup=[Call("inbox", "load", {"tickets": Param("tickets")})],
        axes={"tickets": [tickets, tickets[::-1]], "gap": [1, 2, 3]},
        schedule=[
            Parallel(
                [
                    Call("keyword", "route", {"to": View("inbox", "keyword")}),
                    Ask(
                        q.by(model),
                        scenario={"text": View("inbox", "text")},
                        then=Call("reader", "route", {"to": q.answer}),
                    ),
                ]
            ),
            Parallel(
                [
                    Call(
                        k,
                        "process",
                        {"correct": View("inbox", "correct"), "gap": Param("gap")},
                    )
                    for k in desks
                ]
            ),
        ],
        max_rounds=len(tickets),
        record={f"{k}_{v}": View(k, v) for k in desks for v in desk.view},
    )
