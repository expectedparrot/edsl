"""A visible running tally lets later voters follow or break a consensus."""

from edsl import Agent, AgentList, QuestionCompute, QuestionMultipleChoice, Survey
from edsl.sharedstate import SharedState, SharedStateMap, current
from .shared_state_activity_poll import ACTIVITIES, activity_poll


def build_survey(*, state_id=None):
    states = SharedStateMap(SharedState(poll=activity_poll()), state_id=state_id)
    poll = states.by("weekend").poll
    vote = QuestionMultipleChoice(
        question_name="activity",
        question_text="{% if shared_state.poll.counts %}Votes so far: {% for activity, n in shared_state.poll.counts.items() %}{{ activity }} ({{ n }}){% if not loop.last %}, {% endif %}{% endfor %}.{% else %}You're the first voter.{% endif %} What should we do this weekend?",
        question_options=list(ACTIVITIES),
    )
    tally = QuestionCompute(
        question_name="votes_for_choice",
        question_text="{{ shared_state.poll.counts[activity.answer] }}",
    )
    return Survey(
        [
            poll.read(),
            vote,
            poll.vote(voter=current.agent.respondent_id, activity=vote.answer),
            poll.read(),
            tally,
        ]
    ), states


def demo_agents():
    return AgentList(
        [
            Agent(
                traits=dict(
                    respondent_id=name, preference=choice, follow_majority=follow
                )
            )
            for name, choice, follow in [
                ("Sam", "hike", False),
                ("Jo", "sailing", False),
                ("Kai", "hike", False),
                ("Lee", "beach day", True),
                ("Ali", "sailing", True),
            ]
        ]
    )


def demo_answer(self, question, scenario):
    counts = scenario["shared_state"]["poll"]["counts"]
    if counts and self.traits["follow_majority"]:
        leaders = [choice for choice, n in counts.items() if n == max(counts.values())]
        if len(leaders) == 1:
            return leaders[0]
    return self.traits["preference"]
