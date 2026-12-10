"""Write in a field recording or endorse one proposed by an earlier listener."""

from edsl import QuestionCompute, QuestionFreeText, QuestionMultipleChoice, Survey
from edsl.sharedstate import (
    Command,
    Machine,
    StateType,
    arg,
    current,
    current_value,
    dashboard_table,
    field,
    local,
    map_sequence,
    put,
    record,
    reduce,
    require,
    state_field,
    when,
)

from . import study_board


def build_survey(*, state_id="radio"):
    label = arg("sound").stripped()
    key = label.casefolded()
    titles, votes = field("titles"), field("votes")
    normalized = local("sound").casefolded()
    machine = Machine(
        name="SoundBallot",
        constants={},
        fields={
            "titles": state_field(
                StateType.map(StateType.text(), StateType.text()),
                {"dawn chorus": "Dawn chorus"},
            ),
            "votes": state_field(
                StateType.map(StateType.text(), StateType.integer()), {"dawn chorus": 0}
            ),
            "voters": state_field(
                StateType.map(StateType.text(), StateType.boolean()), {}
            ),
        },
        commands={
            "support": Command(
                inputs={"sound": StateType.text(), "person": StateType.text()},
                effects=(
                    require(
                        (label.length() > 0) & (label.length() <= 80),
                        code="invalid_title",
                    ),
                    require(
                        ~field("voters").contains(arg("person")), code="already_voted"
                    ),
                    when(~titles.contains(key), put("titles", key, label)),
                    put("votes", key, votes.get(key, 0) + 1),
                    put("voters", arg("person"), True),
                ),
            )
        },
        view={
            "choices": titles.values(),
            "counted": field("voters").contains(current_value("respondent_id", "")),
            "status": dashboard_table(
                "Sounds for the midnight broadcast",
                columns={"sound": "Field recording", "votes": "Listeners"},
                rows=reduce(
                    "sort_records",
                    map_sequence(
                        titles.values(),
                        item="sound",
                        value_expr=record(
                            sound=local("sound"), votes=votes.get(normalized, 0)
                        ),
                    ),
                    fields=["votes", "sound"],
                    descending=[True, False],
                ),
                metrics={"Listeners counted": field("voters").length()},
            ),
        },
    )
    states, board = study_board(machine, state_id)
    route = QuestionMultipleChoice(
        question_name="route",
        question_text="Help plan our next radio broadcast. Would you like to suggest a sound or support one already on the board?",
        question_options=["Suggest a sound", "Support a sound"],
    )
    title = QuestionFreeText(
        question_name="nomination",
        question_text="Name a sound we should record (1–80 characters). Your title will appear on the live board. Please leave out personal details.",
    )
    receipt = QuestionCompute(
        question_name="receipt",
        question_text="{{ 'counted' if shared_state.board.counted else 'choose' }}",
    )
    vote = QuestionMultipleChoice(
        question_name="endorsement",
        question_text=(
            "{% if route.answer == 'Suggest a sound' %}Your title needs 1–80 characters "
            "after trimming spaces. You can still back a listed sound. {% endif %}"
            "Which field recording should we make?"
        ),
        question_options="{{ shared_state.board.choices }}",
    )
    survey = Survey(
        [
            board.read(),
            route,
            title,
            board.support(sound=title.answer, person=current.agent.respondent_id),
            board.read(),
            receipt,
            vote,
            board.support(sound=vote.answer, person=current.agent.respondent_id),
        ]
    )
    survey.add_skip_rule(title, "{{ route.answer }} == 'Support a sound'")
    survey.add_stop_rule(receipt, "{{ receipt.answer }} == 'counted'")
    return survey, states
