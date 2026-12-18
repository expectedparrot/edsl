"""Show previous completions at entry and record elapsed time after the final answer.

The explorer measures open-question time in seconds. For another execution
environment pass its duration reference as seconds= when building the survey.
"""

from edsl import Agent, AgentList, QuestionMultipleChoice, Survey
from edsl.sharedstate import (
    Command,
    Machine,
    SharedState,
    SharedStateMap,
    StateType,
    arg,
    current,
    field,
    put,
    reduce,
    state_field,
)


def build_machine():
    durations = field("durations")
    seconds = StateType.number(minimum=0)
    return Machine(
        name="SurveyStatistics",
        constants={},
        fields={"durations": state_field(StateType.map(StateType.text(), seconds), {})},
        commands={
            "finish": Command(
                inputs={"respondent": StateType.text(), "seconds": seconds},
                require=~durations.contains(arg("respondent")),
                effects=(
                    put("durations", arg("respondent"), arg("seconds"), once=True),
                ),
            )
        },
        view={
            "completed": durations.length(),
            "average_seconds": reduce("mean", durations.values()),
            "median_seconds": reduce("median", durations.values()),
        },
    )


def build_survey(*, state_id=None, seconds=current.run.elapsed_seconds):
    states = SharedStateMap(SharedState(stats=build_machine()), state_id=state_id)
    stats = states.by(current.agent.study_id).stats
    travel = QuestionMultipleChoice(
        question_name="travel",
        question_text=(
            "{% if shared_state.stats.completed %}"
            "{{ shared_state.stats.completed }} {{ 'person has' if shared_state.stats.completed == 1 else 'people have' }} completed this survey. "
            "Average time {{ shared_state.stats.average_seconds | round(1) }} s · Median {{ shared_state.stats.median_seconds | round(1) }} s\n\n"
            "{% endif %}How do you usually get around your neighborhood?"
        ),
        question_options=["Walk", "Bike", "Public transit", "Drive", "Other"],
    )
    priority = QuestionMultipleChoice(
        question_name="priority",
        question_text="Which improvement would make the biggest difference to your trips?",
        question_options=[
            "Safer crossings",
            "Protected bike lanes",
            "More frequent transit",
            "Better road maintenance",
        ],
    )
    survey = Survey(
        [
            stats.read(),
            travel,
            priority,
            stats.finish(respondent=current.agent.respondent_id, seconds=seconds),
        ]
    )
    return survey, states


# Scripted playback uses fixed examples so the same path always replays identically.
DEMO_SECONDS = (12, 24, 15, 32, 18)


def demo_agents():
    return AgentList(
        [
            Agent(traits={"respondent_id": name, "study_id": "neighborhood", "turn": i})
            for i, name in enumerate(["Maya", "Leo", "Nia", "Owen", "Eva"])
        ]
    )


def demo_answer(self, question, scenario):
    return question.question_options[
        self.traits["turn"] % len(question.question_options)
    ]
