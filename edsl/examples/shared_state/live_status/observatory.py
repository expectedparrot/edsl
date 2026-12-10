"""Classify practice light curves. Two matching judgments settle each target."""

from edsl import QuestionCompute, QuestionMultipleChoice, Survey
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
    filter_items,
    local,
    map_sequence,
    put,
    record,
    require,
    state_field,
)

from . import study_board

TRACES = {
    "Cygnus": "3 · 3 · 9 · 8 · 3",
    "Lyra": "4 · 3 · 4 · 3 · 4",
    "Draco": "5 · 6 · 5 · 8 · 5",
}
ANSWERS = ["Pulse", "No pulse"]


def build_survey(*, state_id="observatory"):
    reports = field("reports")
    target, person = arg("target"), arg("person")
    vote_type = StateType.choice(ANSWERS)

    def tally(zone, classification):
        return filter_items(
            reports.get(zone, {}).values(),
            item="vote",
            predicate=local("vote") == classification,
        ).length()

    def verdict(zone):
        return choose(
            tally(zone, "Pulse") >= 2,
            "Pulse",
            choose(tally(zone, "No pulse") >= 2, "No pulse", "Open"),
        )

    zone = local("zone")
    machine = Machine(
        name="IndependentSightings",
        constants={"targets": list(TRACES), "traces": TRACES},
        fields={
            "reports": state_field(
                StateType.map(
                    StateType.text(), StateType.map(StateType.text(), vote_type)
                ),
                {},
            )
        },
        commands={
            "classify": Command(
                inputs={
                    "target": StateType.choice(list(TRACES)),
                    "person": StateType.text(),
                    "result": vote_type,
                },
                effects=(
                    require(verdict(target) == "Open", code="target_settled"),
                    require(
                        ~reports.get(target, {}).contains(person),
                        code="repeat_observer",
                    ),
                    put(
                        "reports",
                        target,
                        reports.get(target, {}).with_item(person, arg("result")),
                    ),
                ),
            )
        },
        view={
            "options": filter_items(
                constant("targets"),
                item="zone",
                predicate=(verdict(zone) == "Open")
                & ~reports.get(zone, {}).contains(current_value("respondent_id", "")),
            ),
            "traces": constant("traces"),
            "status": dashboard_table(
                "Independent classifications",
                columns={
                    "target": "Target",
                    "pulse": "Pulse",
                    "quiet": "No pulse",
                    "result": "Verdict",
                },
                rows=map_sequence(
                    constant("targets"),
                    item="zone",
                    value_expr=record(
                        target=zone,
                        pulse=tally(zone, "Pulse"),
                        quiet=tally(zone, "No pulse"),
                        result=verdict(zone),
                    ),
                ),
            ),
        },
    )
    states, board = study_board(machine, state_id)
    gate = QuestionCompute(
        question_name="available",
        question_text="{{ 'open' if shared_state.board.options else 'finished' }}",
    )
    target_q = QuestionMultipleChoice(
        question_name="target",
        question_text="Choose a simulated telescope target that still needs an independent observation.",
        question_options="{{ shared_state.board.options }}",
    )
    observation = QuestionMultipleChoice(
        question_name="signal",
        question_text="Practice light curve for {{ target.answer }}: {{ shared_state.board.traces[target.answer] }}. Is there a distinct pulse above the baseline?",
        question_options=ANSWERS,
    )
    survey = Survey(
        [
            board.read(),
            gate,
            target_q,
            observation,
            board.classify(
                target=target_q.answer,
                person=current.agent.respondent_id,
                result=observation.answer,
            ),
        ]
    )
    survey.add_stop_rule(gate, "{{ available.answer }} == 'finished'")
    return survey, states
