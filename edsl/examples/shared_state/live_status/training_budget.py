"""Allocate a training fund at published course prices and record unmet demand."""

from edsl import QuestionMultipleChoice, Survey, SurveyMessage
from edsl.sharedstate import (
    Command,
    Machine,
    SharedStateAuthoringError,
    StateType,
    arg,
    choose,
    constant,
    current,
    current_value,
    dashboard_table,
    field,
    filter_items,
    local,
    map_sequence,
    put,
    record,
    reduce,
    require,
    state_field,
)
from . import study_board

COURSES = {
    "Spreadsheet modeling": 200,
    "Project planning": 350,
    "Data visualization": 500,
}


def build_survey(*, budget=1000, state_id="training-budget"):
    if type(budget) is not int or budget < 0:
        raise SharedStateAuthoringError(
            "Supply a nonnegative training budget in whole dollars."
        )
    requests = field("requests")
    request = local("request")
    person, course = arg("person"), arg("course")
    cost = constant("prices").get(course)
    funded = filter_items(
        requests.values(), item="request", predicate=request.get("funded")
    )

    # Count each stable respondent's request once, even across repeated writes.
    def counts(entries):
        return reduce(
            "count_by",
            map_sequence(entries, item="request", value_expr=request.get("course")),
        )

    awarded = counts(funded)
    requested = counts(requests.values())
    spent = reduce(
        "sum",
        map_sequence(
            funded,
            item="request",
            value_expr=constant("prices").get(request.get("course")),
        ),
    )
    remaining = constant("budget") - spent
    known = requests.contains(person)
    mine = requests.get(current_value("respondent_id", ""), {})
    machine = Machine(
        name="TrainingFund",
        constants={"budget": budget, "prices": COURSES},
        fields={
            "requests": state_field(
                StateType.map(
                    StateType.text(),
                    StateType.record(
                        {
                            "course": StateType.choice(list(COURSES)),
                            "funded": StateType.boolean(),
                        }
                    ),
                ),
                {},
            )
        },
        commands={
            "request": Command(
                inputs={
                    "person": StateType.text(),
                    "course": StateType.choice(list(COURSES)),
                },
                effects=(
                    require(person.stripped().length() > 0, code="missing_id"),
                    require(
                        ~known | (requests.get(person, {}).get("course") == course),
                        code="request_changed",
                    ),
                    put(
                        "requests",
                        person,
                        record(course=course, funded=cost <= remaining),
                        once=True,
                    ),
                ),
            )
        },
        view={
            "remaining": remaining,
            "booked_course": mine.get("course", ""),
            "receipt": choose(mine.get("funded", False), "Funded", "Waitlisted"),
            "status": dashboard_table(
                "Training requests",
                columns={
                    "course": "Course",
                    "cost": "Cost ($)",
                    "funded": "Funded",
                    "waiting": "Waitlisted",
                },
                rows=[
                    record(
                        course=label,
                        cost=price,
                        funded=awarded.get(label, 0),
                        waiting=requested.get(label, 0) - awarded.get(label, 0),
                    )
                    for label, price in COURSES.items()
                ],
                metrics={
                    "Budget ($)": constant("budget"),
                    "Committed ($)": spent,
                    "Remaining ($)": remaining,
                },
            ),
        },
    )
    states, board = study_board(machine, state_id)
    prices = ", ".join(f"{label} (${price})" for label, price in COURSES.items())
    course_q = QuestionMultipleChoice(
        question_name="course",
        question_options=list(COURSES),
        question_text="Which course would you like to take? "
        + prices
        + ". The fund currently has ${{ shared_state.board.remaining }}. "
        "Requests that exceed the balance when submitted go on the waitlist.",
    )
    receipt = SurveyMessage(
        question_name="receipt",
        question_text="{{ shared_state.board.receipt }}: {{ shared_state.board.booked_course }}.",
    )
    return (
        Survey(
            [
                board.read(),
                course_q,
                board.request(
                    person=current.agent.respondent_id, course=course_q.answer
                ),
                board.read(),
                receipt,
            ]
        ),
        states,
    )
