"""Build portable, offline fixtures for a negotiation and private panel follow-ups."""

import argparse
import json
from pathlib import Path

from edsl import Agent, QuestionFreeText, QuestionYesNo, Survey
from edsl.sharedstate import (
    Command,
    Machine,
    SharedState,
    SharedStateMap,
    StateType,
    append,
    arg,
    current,
    field,
    record,
    set_once,
    state_field,
)
from edsl.workflows import (
    ExecutionPlan,
    ParticipantSelector,
    Workflow,
    WorkflowExperiment,
    human,
    role,
)


def text(name, prompt):
    return QuestionFreeText(question_name=name, question_text=prompt)


def response(step, participant, **answers):
    return dict(step=step, participant=participant, answers=answers)


def negotiation():
    """One public transcript per negotiation. Pause after the opening offer."""
    machine = Machine(
        name="Transcript",
        constants={},
        fields={"turns": state_field(StateType.sequence(), [])},
        commands={
            "say": Command(
                inputs={"speaker": StateType.text(), "message": StateType.text()},
                effects=(
                    append(
                        "turns", record(speaker=arg("speaker"), message=arg("message"))
                    ),
                ),
            )
        },
        view={"turns": field("turns")},
    )
    states = SharedStateMap(SharedState(chat=machine), state_id="negotiations")
    chat = states.by("bike-01").chat
    agents = [
        Agent(name="Robin", traits={"role": "buyer", "limit": "ceiling 130"}),
        Agent(name="Alex", traits={"role": "seller", "limit": "floor 90"}),
    ]
    workflow = Workflow("Used bicycle")
    prompt = "Private limit: {{ participant.limit }}. Public turns: {{ shared_state.chat.turns }}. "
    offer = text("offer", prompt + "Offer a price for the bike.")
    opening = workflow.step(
        "open",
        Survey([offer]),
        assigned_to=role("buyer"),
        reads=(chat.read(),),
        writes=(chat.say(speaker=current.agent.name, message=offer.answer),),
    )
    workflow.pause_after(opening, name="review", read=chat.read())
    counter = text("counter", prompt + "State your final asking price.")
    reply = workflow.step(
        "reply",
        Survey([counter]),
        assigned_to=role("seller"),
        after=opening,
        reads=(chat.read(),),
        writes=(chat.say(speaker=current.agent.name, message=counter.answer),),
    )
    accept = QuestionYesNo(
        question_name="accept", question_text=prompt + "Accept the final asking price?"
    )
    workflow.step(
        "decide",
        Survey([accept]),
        assigned_to=role("buyer"),
        after=reply,
        reads=(chat.read(),),
        writes=(chat.say(speaker=current.agent.name, message=accept.answer),),
    )
    plan = ExecutionPlan().bind(ParticipantSelector.all(), human())
    return WorkflowExperiment(workflow.compile(), [states], agents, plan), [
        response("open", "Robin", offer="I offer 100."),
        response("reply", "Alex", counter="My final price is 110."),
        response("decide", "Robin", accept="Yes"),
    ]


def follow_up():
    """Shuffled replies, a nonreturner and an explicit reviewer release."""
    machine = Machine(
        name="PrivateEstimate",
        constants={},
        fields={"prior": state_field(StateType.optional(StateType.text()), None)},
        commands={
            "save": Command(
                inputs={"value": StateType.text()},
                effects=(set_once("prior", arg("value")),),
            )
        },
        view={"prior": field("prior")},
    )
    states = SharedStateMap(SharedState(panel=machine), state_id="estimates")
    private = states.by(current.agent.name).panel
    agents = [
        Agent(name=name, traits={"role": "panelist", "returning": name != "P02"})
        for name in ("P01", "P02", "P03")
    ]
    agents.append(Agent(name="Editor", traits={"role": "reviewer"}))
    workflow = Workflow("Private follow-up")
    estimate = text("estimate", "Estimate the number of orders next week.")
    first = workflow.step(
        "estimate",
        Survey([estimate]),
        assigned_to=role("panelist"),
        writes=(private.save(value=estimate.answer),),
    )
    summary = text(
        "summary",
        "Supply the reviewed group summary approved for all returning panelists.",
    )
    approval = workflow.step(
        "review", Survey([summary]), after=first, assigned_to=role("reviewer")
    )
    revision = text(
        "revision",
        "Your first estimate was {{ shared_state.panel.prior }}. "
        + approval.answer("summary").template
        + " What is your revised estimate?",
    )
    workflow.step(
        "revise",
        Survey([revision]),
        after=approval,
        assigned_to=ParticipantSelector({"role": "panelist", "returning": True}),
        reads=(private.read(),),
    )
    plan = ExecutionPlan().bind(ParticipantSelector.all(), human())
    return WorkflowExperiment(workflow.compile(), [states], agents, plan), [
        response("estimate", "P03", estimate="840"),
        response("estimate", "P01", estimate="510"),
        response("estimate", "P02", estimate="690"),
        response("review", "Editor", summary="The panel mean was 680 orders."),
        response("revise", "P03", revision="790"),
        response("revise", "P01", revision="540"),
    ]


def build(directory):
    directory.mkdir(parents=True, exist_ok=False)
    for name, example in (("negotiation", negotiation), ("follow-up", follow_up)):
        experiment, replies = example()
        experiment.save(directory / f"{name}.json")
        (directory / f"{name}-answers.json").write_text(
            json.dumps(replies, indent=2) + "\n", encoding="utf-8"
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "directory", type=Path, help="New folder for the experiments and replay answers"
    )
    build(parser.parse_args().directory)
