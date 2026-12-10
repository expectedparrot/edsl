"""Volunteer hours unlock a crew-planning question on the threshold ballot."""

from edsl import QuestionCompute, QuestionMultipleChoice, Survey
from edsl.sharedstate import (
    Command,
    Machine,
    StateType,
    arg,
    assign,
    choose,
    constant,
    dashboard_table,
    field,
    local,
    map_sequence,
    put,
    record,
    state_field,
)

from . import study_board

HOURS = {"1 hour": 1, "2 hours": 2, "3 hours": 3}
CREWS = ["Wall preparation", "Painting", "Cleanup"]


def build_survey(*, state_id="mural"):
    total, target = field("hours"), constant("target")
    role = arg("role")
    machine = Machine(
        name="MuralCrew",
        constants={"values": HOURS, "crews": CREWS, "target": 8},
        fields={
            "hours": state_field(StateType.integer(minimum=0), 0),
            "roles": state_field(
                StateType.map(StateType.text(), StateType.integer()),
                dict.fromkeys(CREWS, 0),
            ),
        },
        commands={
            "pledge": Command(
                inputs={"choice": StateType.choice(list(HOURS))},
                effects=(
                    assign("hours", total + constant("values").get(arg("choice"))),
                ),
            ),
            "join": Command(
                inputs={"role": StateType.choice(CREWS)},
                require=total >= target,
                effects=(put("roles", role, field("roles").get(role) + 1),),
            ),
        },
        view={
            "ready": total >= target,
            "status": dashboard_table(
                "Mural workday",
                columns={"crew": "Crew", "people": "Volunteers"},
                rows=map_sequence(
                    constant("crews"),
                    item="role",
                    value_expr=record(
                        crew=local("role"), people=field("roles").get(local("role"))
                    ),
                ),
                metrics={
                    "Pledged hours": total,
                    "Hours needed": target,
                    "Crew planning": choose(total >= target, "Open", "Waiting"),
                },
            ),
        },
    )
    states, board = study_board(machine, state_id)
    hours = QuestionMultipleChoice(
        question_name="hours",
        question_text="How much time could you give to paint the underpass mural? At eight pledged hours we can start assigning crews.",
        question_options=list(HOURS),
    )
    gate = QuestionCompute(
        question_name="planning",
        question_text="{{ 'open' if shared_state.board.ready else 'waiting' }}",
    )
    crew = QuestionMultipleChoice(
        question_name="crew",
        question_text="We have enough hours. Which crew would you like to join?",
        question_options=CREWS,
    )
    survey = Survey(
        [
            board.read(),
            hours,
            board.pledge(choice=hours.answer),
            board.read(),
            gate,
            crew,
            board.join(role=crew.answer),
        ]
    )
    survey.add_stop_rule(gate, "{{ planning.answer }} == 'waiting'")
    return survey, states
