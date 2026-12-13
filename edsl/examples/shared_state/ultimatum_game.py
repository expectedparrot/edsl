"""Two independent pairs divide $100, with a payoff read after each decision."""

from edsl import (
    Agent,
    AgentList,
    QuestionCompute,
    QuestionMultipleChoice,
    QuestionNumerical,
    Survey,
)
from edsl.sharedstate import SharedState, SharedStateMap, current
from .economic_game_ultimatum import ultimatum_game


def build_survey(*, state_id=None):
    states = SharedStateMap(SharedState(game=ultimatum_game()), state_id=state_id)
    game = states.by(current.agent.pair_id).game
    offer = QuestionNumerical(
        question_name="offer",
        question_text="How much of $100 will you offer your partner? You keep the rest if they accept. If they reject, you both get $0.",
        min_value=0,
        max_value=100,
    )
    decision = QuestionMultipleChoice(
        question_name="decision",
        question_text="{{ shared_state.game.proposer }} offers you ${{ shared_state.game.offer }} and keeps ${{ 100 - shared_state.game.offer }}. Do you accept? Rejection pays both of you $0.",
        question_options=["accept", "reject"],
    )
    payoff = QuestionCompute(
        question_name="payout",
        question_text="Proposer ${{ shared_state.game.payoffs.proposer }}, responder ${{ shared_state.game.payoffs.responder }}",
    )
    survey = Survey(
        [
            offer,
            game.offer(player=current.agent.respondent_id, amount=offer.answer),
            game.read(),
            decision,
            game.respond(player=current.agent.respondent_id, decision=decision.answer),
            game.read(),
            payoff,
        ]
    )
    survey.add_skip_rule("offer", "'{{ agent.role }}' != 'proposer'")
    survey.add_stop_rule(offer, "{{ offer.answer }} >= 0")
    return survey, states


def demo_agents():
    return AgentList(
        [
            Agent(traits=dict(respondent_id=name, pair_id=pair, role=role, reply=reply))
            for name, pair, role, reply in [
                ("Ana", "A", "proposer", 40),
                ("Ben", "A", "responder", "accept"),
                ("Cam", "B", "proposer", 10),
                ("Dev", "B", "responder", "reject"),
            ]
        ]
    )


def demo_answer(self, question, scenario):
    return self.traits["reply"]
