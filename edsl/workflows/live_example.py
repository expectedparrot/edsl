"""Portable repeated public-goods example for the live participant runtime."""

from edsl import Agent, QuestionMultipleChoice, QuestionNumerical, Survey
from edsl.sharedstate import (
    Command,
    Machine,
    SharedState,
    SharedStateMap,
    StateType,
    arg,
    assign,
    choose,
    current,
    field,
    put,
    state_field,
)
from .authoring import Workflow, role
from .execution import ExecutionPlan, human, llm, scripted
from .definition import ParticipantHistory, ParticipantSelector
from .experiment import WorkflowExperiment


def public_goods_experiment(
    *,
    players=4,
    rounds=2,
    groups=1,
    ai_players=0,
    model=None,
    service=None,
    model_parameters=None,
    history="none",
):
    """One independent group scope per round; settlement is a machine command.

    Each player receives ten tokens. The common pot is doubled and shared
    equally. Contribution records stay sealed until the round is settled.
    """
    if players < 2 or rounds < 1 or groups < 1:
        raise ValueError("Use at least two players per group and one round/group.")
    if not 0 <= ai_players <= players:
        raise ValueError("ai_players must be between zero and players per group")
    if ai_players and (not model or not service):
        raise ValueError("AI players require an explicit model and service")
    if not ai_players and (model or service or model_parameters):
        raise ValueError("Model options require AI players")
    if history not in {"none", "previous-round", "all-rounds"}:
        raise ValueError("Unsupported participant history policy")
    machine = Machine(
        name="PublicGoodsRound",
        constants={},
        fields={
            "contributions": state_field(StateType.map(), {}),
            "total": state_field(StateType.number(), 0),
            "settled": state_field(StateType.boolean(), False),
        },
        commands={
            "contribute": Command(
                inputs={
                    "player": StateType.text(),
                    "amount": StateType.number(minimum=0, maximum=10),
                },
                require=(field("settled") == False)
                & (~field("contributions").contains(arg("player"))),
                effects=(
                    put("contributions", arg("player"), arg("amount"), once=True),
                    assign("total", field("total") + arg("amount")),
                ),
            ),
            "settle": Command(
                inputs={},
                require=(field("contributions").length() == players)
                & (field("settled") == False),
                effects=(assign("settled", True),),
            ),
        },
        view={
            "settled": field("settled"),
            "total": choose(field("settled"), field("total"), None),
            "share": choose(field("settled"), field("total") * 2 / players, None),
            "contributions": choose(field("settled"), field("contributions"), {}),
        },
        complete_when=field("settled"),
    )
    state = SharedStateMap(SharedState(game=machine), state_id="public-goods")
    workflow = Workflow("Public goods experiment")
    agents = []
    for group_index in range(1, groups + 1):
        group_name = f"group-{group_index}"
        selector = ParticipantSelector({"group": group_name, "role": "player"})
        agents.extend(
            Agent(
                name=f"{group_name}-player-{i}",
                traits={
                    "group": group_name,
                    "role": "player",
                    "controller": "human" if i <= players - ai_players else "ai",
                },
            )
            for i in range(1, players + 1)
        )
        agents.append(
            Agent(
                name=f"{group_name}-settler",
                traits={"group": group_name, "role": "settler"},
            )
        )
        previous = None
        feedback_steps = []
        for round_number in range(1, rounds + 1):
            game = state.by(f"{group_name}/round-{round_number}").game
            contribution = QuestionNumerical(
                question_name="contribution",
                min_value=0,
                max_value=10,
                question_text=f"Round {round_number} of {rounds}. You have 10 tokens. How many will you contribute? "
                f"The group's contributions are doubled and shared equally among {players} players. "
                "You also keep any tokens you do not contribute. Choices are private until everyone has submitted.",
            )
            decision = workflow.step(
                f"{group_name}-contribute-{round_number}",
                Survey([contribution]),
                assigned_to=selector,
                after=previous,
                visible_to=role("settler"),
                participant_history=tuple(
                    ParticipantHistory(name, ("acknowledge",))
                    for name in (
                        feedback_steps
                        if history == "all-rounds"
                        else feedback_steps[-1:] if history == "previous-round" else []
                    )
                ),
                reads=(game.read(),),
                writes=(
                    game.contribute(
                        player=current.agent.name, amount=contribution.answer
                    ),
                ),
            )
            settle = workflow.step(
                f"{group_name}-settle-{round_number}",
                Survey(
                    [
                        QuestionMultipleChoice(
                            question_name="settle",
                            question_text="Settle the completed round.",
                            question_options=["Settle"],
                        )
                    ]
                ),
                assigned_to=ParticipantSelector(
                    {"group": group_name, "role": "settler"}
                ),
                after=decision,
                writes=(game.settle(),),
                visible_to=role("settler"),
            )
            feedback = QuestionMultipleChoice(
                question_name="acknowledge",
                question_options=["Continue"],
                question_text=f"Round {round_number} results. "
                "The group contributed {{ shared_state.game.total }} tokens. "
                "Your contribution was {{ shared_state.game.contributions[participant.name] }}. "
                "Your payoff is {{ 10 - shared_state.game.contributions[participant.name] + shared_state.game.share }} tokens.",
            )
            previous = workflow.step(
                f"{group_name}-feedback-{round_number}",
                Survey([feedback]),
                assigned_to=selector,
                after=settle,
                reads=(game.read(),),
            )
            feedback_steps.append(previous.name)
    plan = (
        ExecutionPlan()
        .bind(ParticipantSelector({"controller": "human"}), human())
        .bind(role("settler"), scripted(answers={"settle": "Settle"}))
    )
    if ai_players:
        plan = plan.bind(
            ParticipantSelector({"controller": "ai"}),
            llm(model=model, service=service, parameters=model_parameters or {}),
        )
    return WorkflowExperiment(
        workflow.compile(),
        [state],
        agents,
        plan,
        metadata={"seed": "public-goods-demo", "participant_history_policy": history},
    )
