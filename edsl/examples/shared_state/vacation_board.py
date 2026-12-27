"""Plan a week in Germany with a shared board. Run with --help for options."""

import argparse
from pathlib import Path

from jinja2 import Template

from edsl import (
    Agent,
    AgentList,
    InterviewSchedule,
    Model,
    QuestionFreeText,
    QuestionMultipleChoice,
    Scenario,
    Survey,
)
from edsl.runner import Runner
from edsl.sharedstate import SharedState, SharedStateMap, current
from edsl.examples.shared_state.machine_primitives.message_board import build_machine


# Each entry is a research note, its source, and a possible follow-up for rehearsal.
DAYS = {
    "Day 1 · Berlin arrival": (
        "Brandenburg Gate is a short walk from the Reichstag and Unter den Linden.",
        "https://www.visitberlin.de/en/berlin-tourist-info-centre-brandenburg-gate",
        "If the flight is late, let's meet at the gate and skip the longer walk.",
    ),
    "Day 2 · Berlin history": (
        "The Berlin Wall Memorial on Bernauer Straße has an outdoor exhibition and a documentation centre.",
        "https://www.visitberlin.de/en/berlin-wall-memorial",
        "Let's start outside and save the documentation centre for bad weather.",
    ),
    "Day 3 · Berlin art": (
        "The Neues Museum on Museum Island has an Egyptian collection and exhibits on prehistory.",
        "https://www.visitberlin.de/en/neues-museum-new-museum",
        "One museum is enough for me. I'll check opening days before we buy tickets.",
    ),
    "Day 4 · Berlin to Hamburg": (
        "Deutsche Bahn lists direct trains from Berlin Hbf to Hamburg Hbf. Times depend on the date.",
        "https://www.bahn.de/reisen/view/verbindung/berlin/hamburg.shtml",
        "I'll compare direct departures once we have dates. Can we leave the evening free?",
    ),
    "Day 5 · Hamburg waterfront": (
        "Pickhubenbrücke overlooks the canals and brick warehouses of the Speicherstadt.",
        "https://www.hamburg-travel.com/see-explore/historic-hamburg/pickhubenbruecke/",
        "Let's meet on the bridge for photos and find a café if it rains.",
    ),
    "Day 6 · Hamburg parks": (
        "Planten un Blomen has a Japanese garden, a tea pavilion and a rose garden.",
        "https://www.hamburg-travel.com/see-explore/green-hamburg/parks-green-spaces/planten-un-blomen/",
        "I'll sort out a picnic. Let's make the rose garden our meeting point.",
    ),
    "Day 7 · Hamburg departure": (
        "Jungfernstieg is a promenade on the Binnenalster in central Hamburg.",
        "https://www.hamburg-travel.com/barrier-free-travel/information-service/the-alster-lake-in-hamburg-in-isl/",
        "Let's keep the lakeside walk optional until we know our departure time.",
    ),
}
PEOPLE = (
    ("Maya", "keep transfers simple and build in slack"),
    ("Jonas", "seek local history and architecture"),
    ("Priya", "find good meals and stay within a modest budget"),
    ("Theo", "make time for parks and photography"),
    ("Sam", "plan for rain and limited walking"),
    ("Lena", "look for art and quiet time"),
)
TRIP = """We are friends planning seven days in Germany, three nights each in Berlin
and Hamburg with one train ride from Berlin to Hamburg on day 4. No dates yet.
The group is {{ roster }}.
You are {{ agent.name }}. Your priority is to {{ agent.priority }}.
Round {{ run.round }}.
"""
BOARD = """Here is the group board so far:
{% for m in shared_state.board.messages %}{{ m['id'] }} | {{ m['topic'] }} | {{ m['author'] }}{% if m['reply_to'] %} replying to {{ m['reply_to'] }}{% endif %} | {{ m['body'] }}
{% else %}No posts yet.
{% endfor %}
"""


def build_survey():
    machine = build_machine(DAYS)
    machine.validate()
    states = SharedStateMap(SharedState(board=machine))
    board = states.by(current.agent.trip).board
    target = QuestionMultipleChoice(
        question_name="target",
        question_text=TRIP
        + BOARD
        + """
{% if shared_state.board.remaining %}Which unclaimed day will you plan for us?
{% else %}Choose a post by another traveler to reply to, or start a new thread
for a missing topic such as hotels. Prefer an unanswered question from someone else.
Check for scheduling conflicts or unresolved tradeoffs.
{% endif %}""",
        question_options="{{ shared_state.board.options }}",
        include_comment=False,
    )
    message = QuestionFreeText(
        question_name="message",
        question_text=TRIP
        + """
Your choice is {{ target.answer }}.
{% if shared_state.board.remaining %}Your research note for this day is
{{ notes[target.answer] }}
Share the finding in your own words. Plan just this day. Offer to handle
one small task yourself, or ask friends to choose between two ways to spend the day.
Choose a fresh angle that reflects your priority, like pacing, a meal or a rain plan.
{% elif target.answer == 'New thread' %}"""
        + BOARD
        + """Offer to organize an overlooked part of the trip such as
lodging, shared expenses or keeping the group together. Propose a decision.
{% else %}{% for post in shared_state.board.messages if post['id'] == target.answer %}
You are replying to {{ post['author'] }} on {{ post['topic'] }}.
They wrote "{{ post['body'] }}"
{% for reply in shared_state.board.messages if reply['reply_to'] == target.answer %}
{{ reply['author'] }} already said "{{ reply['body'] }}"
{% endfor %}
Address {{ post['author'] }} directly. You are {{ agent.name }}.
{% endfor %}
Resolve a choice with a reason, suggest a concrete change or volunteer to do work.
Add something new. Stick to that topic.
{% endif %}
Write only your post in a friendly voice, at most 45 words. No heading or signature.
Use only the locations mentioned here. No named restaurants or new attractions.
Use day numbers, never today or tomorrow. Day 4 starts in Berlin and ends in Hamburg.
Focus on what we want to do together. Leave all pricing, ticketing and schedules
for later. Never assert facts beyond the notes or claim to have made arrangements.""",
    )
    return Survey(
        [
            board.read(),
            target,
            message,
            board.post(
                author=current.agent.name,
                round=current.run.round,
                target=target.answer,
                body=message.answer,
            ),
        ]
    )


def rehearsal(self, question, scenario):
    """Choose a remaining day or respond to another traveler's suggestion."""
    board = scenario["shared_state"]["board"]
    if board["remaining"]:
        target = board["remaining"][0]
        if question.question_name == "target":
            return target
        return f"I'll plan this day. {DAYS[target][0]} Shall we make that our focus?"
    answered = {m["reply_to"] for m in board["messages"]}
    others = [m for m in board["messages"] if m["author"] != self.name]
    choices = others or board["messages"]
    post = next((m for m in choices if m["id"] not in answered), choices[-1])
    if question.question_name == "target":
        return post["id"]
    return f"{post['author']}, {DAYS[post['topic']][2]}"


def build_job(n=4, rounds=None, model=None):
    if n < 1:
        raise ValueError("At least one traveler is required")
    if rounds is None:
        rounds = (len(DAYS) + n - 1) // n + 1
    if rounds < 1:
        raise ValueError("At least one round is required")
    people = AgentList()
    for i in range(n):
        name, priority = PEOPLE[i % len(PEOPLE)]
        person = Agent(
            name=name if i < len(PEOPLE) else f"{name} {i + 1}",
            traits={"priority": priority, "turn": i, "trip": "Germany"},
        )
        if model is None:
            person.add_direct_question_answering_method(rehearsal)
        people.append(person)
    research = Scenario(
        {
            "roster": ", ".join(a.name for a in people),
            "notes": {day: info[0] for day, info in DAYS.items()},
        }
    )
    job = build_survey().by(people).by(research).by(model or Model("test"))
    job.run_config.parameters.interview_schedule = InterviewSchedule.rounds(
        count=rounds,
        group_by="trip",
        order_by="turn",
        within_round="serial",
        state_visibility="live",
    )
    return job


def board_state(results):
    return results.shared_state["bindings"][0]["exit_snapshots"][0]["state"]["board"]


def run(job):
    schedule = job.run_config.parameters.interview_schedule
    with Runner(interview_schedule=schedule) as runner:
        handle = runner.submit(job, cache=False)
        results = handle.results(stop_on_exception=True)
        if results.has_unfixed_exceptions:
            raise RuntimeError(f"Interview failed: {handle.errors()}")
    if len(board_state(results)["messages"]) != len(job.agents) * schedule.count:
        raise RuntimeError("Some travelers failed to post. Check the state events.")
    return results


def save_board(results, output):
    """Write a self-contained replay from the final append-only log."""
    template = Template(
        Path(__file__).with_suffix(".html.j2").read_text(encoding="utf-8")
    )
    page = template.render(
        messages=board_state(results)["messages"],
        days=[(day, note, url) for day, (note, url, _) in DAYS.items()],
        model=results[0].model.model,
        run_id=results.shared_state["bindings"][0]["state_id"],
    )
    Path(output).write_text(page, encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--agents", type=int, default=4)
    parser.add_argument(
        "--rounds", type=int, help="Default covers the week plus one discussion round"
    )
    parser.add_argument(
        "--ollama",
        metavar="MODEL",
        help="Use a local Ollama model instead of scripted replies",
    )
    parser.add_argument("--output", type=Path, default=Path("germany-board"))
    args = parser.parse_args()
    model = None
    if args.ollama:
        model = Model(
            args.ollama,
            service_name="ollama",
            reasoning_effort="none",
            temperature=0.85,
        )
    job = build_job(args.agents, args.rounds, model)
    args.output.mkdir(parents=True, exist_ok=True)
    if model is not None:
        job.save(str(args.output / "jobs.ep"))
    try:
        results = run(job)
    finally:
        if args.ollama:
            import asyncio
            from edsl.inference_services.services.ollama_service import OllamaService

            asyncio.run(OllamaService.close_async_clients())
    results.save(str(args.output / "results.ep"))
    save_board(results, args.output / "board.html")
    board = board_state(results)
    print(
        f"{len(board['messages'])} posts, {len(board['owners'])}/7 days claimed. "
        f"Open {args.output / 'board.html'}"
    )


if __name__ == "__main__":
    main()
