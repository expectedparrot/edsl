"""Rank neighborhood improvements and display their mean positions in Coopr."""

from edsl import QuestionRank, Survey
from edsl.sharedstate import (
    Command,
    Machine,
    SharedState,
    SharedStateMap,
    StateType,
    arg,
    assign,
    choose,
    constant,
    dashboard_table,
    field,
    fold,
    local,
    map_sequence,
    record,
    reduce,
    state_field,
)

OPTIONS = [
    "Safer crossings",
    "More street trees",
    "Protected bike lanes",
    "Better bus shelters",
]


def build_survey(*, state_id=None):
    options = constant("options")
    ballot = arg("ranking")
    totals = field("position_totals")
    count = field("ballots")
    option = local("option")
    i = local("i")
    ranked_option = ballot.at(i)
    add_ballot = fold(
        constant("indices"),
        totals,
        item="i",
        accumulator="sums",
        body=local("sums").with_item(
            ranked_option, local("sums").get(ranked_option) + i + 1
        ),
    )
    rows = map_sequence(
        options,
        item="option",
        value_expr=record(
            option=option, average=choose(count > 0, totals.get(option) / count, None)
        ),
    )
    machine = Machine(
        name="AverageRanks",
        constants={"options": OPTIONS, "indices": list(range(len(OPTIONS)))},
        fields={
            "position_totals": state_field(
                StateType.map(StateType.text(), StateType.integer()),
                dict.fromkeys(OPTIONS, 0),
            ),
            "ballots": state_field(StateType.integer(minimum=0), 0),
        },
        commands={
            "vote": Command(
                inputs={"ranking": StateType.rank(options)},
                effects=(
                    assign("position_totals", add_ballot),
                    assign("ballots", count + 1),
                ),
            )
        },
        view={
            "leaderboard": dashboard_table(
                "Average ranks",
                columns={
                    "option": "Neighborhood improvement",
                    "average": "Average rank (1 = first)",
                },
                rows=choose(
                    count > 0,
                    reduce("sort_records", rows, fields=["average", "option"]),
                    rows,
                ),
                metrics={"Ballots counted": count},
            )
        },
    )
    states = SharedStateMap(SharedState(priorities=machine), state_id=state_id)
    priorities = states.by("study").priorities
    question = QuestionRank(
        question_name="priorities",
        question_text="Rank these neighborhood improvements, most important first.",
        question_options=OPTIONS,
        num_selections=len(OPTIONS),
    )
    return (
        Survey([priorities.read(), question, priorities.vote(ranking=question.answer)]),
        states,
    )
