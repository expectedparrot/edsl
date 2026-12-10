"""Balance label exposures on entry. Count quiz responses separately from starts."""

from edsl import QuestionMultipleChoice, Survey
from edsl.sharedstate import (
    Command,
    Machine,
    StateType,
    arg,
    choose,
    constant,
    current,
    current_value,
    dashboard_table,
    field,
    local,
    map_sequence,
    put,
    record,
    state_field,
    when,
)

from . import study_board

LABELS = {
    "Technical": "A cyanotype is an iron-salt photographic process. An opaque object blocks ultraviolet light and leaves an unexposed silhouette.",
    "Story": "Imagine laying a fern on blue-print paper in the sun. Lift it away: the paper stayed pale wherever the fern cast its shadow.",
}
ANSWERS = ["It stays pale", "It turns dark blue", "It glows"]


def build_survey(*, state_id="museum"):
    arms = list(LABELS)
    starts, finishes, correct = field("starts"), field("finishes"), field("correct")
    person = arg("person")
    fresh = ~field("assignments").contains(person)
    next_arm = choose(
        starts.get("Technical") <= starts.get("Story"), "Technical", "Story"
    )
    arm = field("assignments").get(person)
    row = local("arm")
    counts = StateType.map(StateType.text(), StateType.integer())
    machine = Machine(
        name="MuseumLabels",
        constants={"labels": LABELS, "arms": arms},
        fields={
            "assignments": state_field(
                StateType.map(StateType.text(), StateType.text()), {}
            ),
            "answered": state_field(
                StateType.map(StateType.text(), StateType.boolean()), {}
            ),
            **{
                k: state_field(counts, dict.fromkeys(arms, 0))
                for k in ["starts", "finishes", "correct"]
            },
        },
        commands={
            "allocate": Command(
                inputs={"person": StateType.text()},
                timing="before_question",
                effects=(
                    when(fresh, put("assignments", person, next_arm)),
                    when(fresh, put("starts", next_arm, starts.get(next_arm) + 1)),
                ),
            ),
            "answer": Command(
                inputs={
                    "person": StateType.text(),
                    "choice": StateType.choice(ANSWERS),
                },
                require=field("assignments").contains(person)
                & ~field("answered").contains(person),
                effects=(
                    put("answered", person, True),
                    put("finishes", arm, finishes.get(arm) + 1),
                    when(
                        arg("choice") == ANSWERS[0],
                        put("correct", arm, correct.get(arm) + 1),
                    ),
                ),
            ),
        },
        view={
            "label": constant("labels").get(
                field("assignments").get(current_value("respondent_id", ""), ""), ""
            ),
            "status": dashboard_table(
                "Which label teaches the idea?",
                columns={
                    "arm": "Exhibit label",
                    "starts": "Shown",
                    "answers": "Answered",
                    "correct": "Correct",
                    "rate": "Correct (%)",
                },
                rows=map_sequence(
                    constant("arms"),
                    item="arm",
                    value_expr=record(
                        arm=row,
                        starts=starts.get(row),
                        answers=finishes.get(row),
                        correct=correct.get(row),
                        rate=choose(
                            finishes.get(row) > 0,
                            correct.get(row) * 100 / finishes.get(row),
                            None,
                        ),
                    ),
                ),
            ),
        },
    )
    states, board = study_board(machine, state_id)
    quiz = QuestionMultipleChoice(
        question_name="print_quiz",
        question_text="{{ shared_state.board.label }}\n\nWhat happens to the part of the paper underneath an opaque object?",
        question_options=ANSWERS,
    )
    return (
        Survey(
            [
                board.allocate(person=current.agent.respondent_id),
                board.read(),
                quiz,
                board.answer(person=current.agent.respondent_id, choice=quiz.answer),
            ]
        ),
        states,
    )
