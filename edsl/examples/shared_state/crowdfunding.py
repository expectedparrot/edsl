"""Pledges accumulate until a community garden reaches its funding goal."""

from edsl import (
    Agent,
    AgentList,
    InterviewSchedule,
    QuestionCompute,
    QuestionMultipleChoice,
    Survey,
)
from edsl.sharedstate import (
    Command,
    Machine,
    SharedState,
    SharedStateMap,
    StateType,
    arg,
    assign,
    constant,
    current,
    field,
    put,
    state_field,
)

AMOUNTS = (0, 10, 20, 30, 40, 50)


def build_machine():
    amount = StateType.choice(AMOUNTS)
    funded = field("total") >= constant("goal")
    return Machine(
        name="GardenFund",
        constants={"goal": 100},
        fields={
            "total": state_field(StateType.integer(minimum=0), 0),
            "pledges": state_field(StateType.map(StateType.text(), amount), {}),
        },
        commands={
            "pledge": Command(
                inputs={"donor": StateType.text(), "amount": amount},
                require=(~funded) & (~field("pledges").contains(arg("donor"))),
                effects=(
                    put("pledges", arg("donor"), arg("amount")),
                    assign("total", field("total") + arg("amount")),
                ),
            )
        },
        view={"total": field("total"), "goal": constant("goal"), "funded": funded},
        complete_when=funded,
    )


def build_survey(*, state_id=None):
    states = SharedStateMap(SharedState(fund=build_machine()), state_id=state_id)
    fund = states.by(current.agent.study_id).fund
    pledge = QuestionMultipleChoice(
        question_name="pledge",
        question_text="Our community garden has raised ${{ shared_state.fund.total }} toward its ${{ shared_state.fund.goal }} goal. How many dollars will you pledge? Funding closes once we reach the goal.",
        question_options=list(AMOUNTS),
    )
    progress = QuestionCompute(
        question_name="progress",
        question_text="{% if shared_state.fund.funded %}Funded at ${{ shared_state.fund.total }}{% else %}${{ shared_state.fund.goal - shared_state.fund.total }} to go{% endif %}",
    )
    survey = Survey(
        [
            fund.read(),
            pledge,
            fund.pledge(donor=current.agent.respondent_id, amount=pledge.answer),
            fund.read(),
            progress,
        ]
    )
    schedule = InterviewSchedule.grouped_round_robin(
        "study_id", "turn", stop_when=fund.is_complete()
    )
    return survey, states, schedule


def demo_agents():
    return AgentList(
        [
            Agent(
                traits=dict(
                    respondent_id=name, study_id="garden", turn=i, amount=amount
                )
            )
            for i, (name, amount) in enumerate(
                [("Ari", 20), ("Ren", 30), ("Bo", 10), ("Max", 40), ("Zoe", 20)]
            )
        ]
    )


def demo_answer(self, question, scenario):
    return self.traits["amount"]
