"""Regenerate the tutorial diagrams and self-contained offline gallery."""

from pathlib import Path
import argparse
import base64
import json
import textwrap
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
parser = argparse.ArgumentParser(
    description="Render the offline survey design gallery using EDSL and Graphviz."
)
parser.add_argument("--output", type=Path, default=ROOT / "assets" / "randomization")
OUT = parser.parse_args().output
OUT.mkdir(parents=True, exist_ok=True)
COMMON = """from edsl import (Survey, QuestionFreeText, QuestionMultipleChoice,
                  QuestionLinearScale, QuestionMatrix, QuestionCompute)
from edsl.sharedstate import (SharedState, SharedStateMap, balanced_allocator,
                              current, Machine, Command, StateType,
                              state_field, field, arg, put, reduce)

def text(name, wording):
    return QuestionFreeText(question_name=name, question_text=wording)

def choice(name, wording, options):
    return QuestionMultipleChoice(question_name=name, question_text=wording,
                                 question_options=options)

def rating(name, wording):
    return QuestionLinearScale(question_name=name, question_text=wording,
                               question_options=[1, 2, 3, 4, 5])
"""
EXAMPLES = []


def add(slug, title, category, desc, notice, code, kind="survey"):
    EXAMPLES.append(
        dict(
            slug=slug,
            title=title,
            category=category,
            desc=desc,
            notice=notice,
            code=textwrap.dedent(code).strip(),
            kind=kind,
        )
    )


add(
    "pulse",
    "A simple pulse survey",
    "Foundations",
    "Three questions in a fixed sequence: visit frequency, satisfaction, and a final suggestion.",
    "Start with the plain sequence. There are no routing gates or randomization policies.",
    """
    survey = Survey([
        choice("visits", "How often do you visit our bakery?", ["Weekly", "Monthly", "First visit"]),
        rating("satisfaction", "How satisfied were you today?"),
        text("improvement", "What one thing should we improve?"),
    ])
""",
)
add(
    "routing",
    "Consent and conditional follow-up",
    "Foundations",
    "A consent screen ends the interview for nonparticipants. A follow-up appears only after a low rating.",
    "The green skip gate is checked before the follow-up; the blue stop rule ends the survey.",
    """
    survey = Survey([
        choice("consent", "Would you like to take part?", ["Yes", "No"]),
        rating("service", "How would you rate the service?"),
        text("problem", "What went wrong with your visit?"),
        text("closing", "Anything else you would like to share?"),
    ])
    survey.add_stop_rule("consent", "{{ consent.answer }} == 'No'")
    survey.add_skip_rule("problem", "{{ service.answer }} >= 4")
""",
)
add(
    "pages",
    "Questions grouped into pages",
    "Foundations",
    "A background page and an experience page organize a short customer questionnaire.",
    "Green regions are page groups. Grouping questions does not randomize them.",
    """
    survey = Survey([
        choice("frequency", "How often do you visit?", ["Often", "Sometimes", "Rarely"]),
        choice("occasion", "What brings you in today?", ["Breakfast", "Lunch", "A treat"]),
        rating("quality", "Rate the quality of your food."),
        rating("value", "Rate the value for money."),
        text("closing", "What should we know?"),
    ])
    survey.add_question_group("frequency", "occasion", "background")
    survey.add_question_group("quality", "value", "experience")
""",
)
add(
    "piping",
    "Answers and context feed a question",
    "Foundations",
    "The follow-up refers to an earlier choice, a scenario input, and an agent trait.",
    "Dashed links are dependencies. They explain where wording comes from, not where the respondent goes next.",
    """
    survey = Survey([
        choice("favorite", "Which product is your favorite?", ["Bread", "Pastry", "Coffee"]),
        text("reason", "Why did you choose {{ favorite.answer }} at {{ location }}?"),
        text("local", "As a resident of {{ agent.city }}, what would you add?"),
    ])
""",
)
add(
    "shuffle-exit",
    "Shuffle questions, then branch",
    "Randomization",
    "Two product ratings can swap order. A block-exit rule decides whether to skip the recommendation question.",
    "The exit rule attaches to the block: it runs after the last presented rating, whichever rating that is.",
    """
    survey = Survey([
        text("intro", "Think about your visit today."),
        rating("bread", "How would you rate the bread?"),
        rating("coffee", "How would you rate the coffee?"),
        text("recommend", "What would make you recommend us?"),
        text("closing", "Any final thoughts?"),
    ])
    survey.randomize_question_order("product_ratings", ["bread", "coffee"])
    survey.add_block_exit_rule("product_ratings", "{{ bread.answer }} >= 4 and {{ coffee.answer }} >= 4", "closing")
""",
)
BLOCKS = """survey = Survey([
    text("intro", "Think about your most recent visit."),
    rating("taste", "Rate the taste."), rating("freshness", "Rate the freshness."),
    rating("speed", "Rate the speed of service."), rating("welcome", "Rate the welcome."),
    text("closing", "Any final comments?"),
])
blocks = {"food": ["taste", "freshness"], "service": ["speed", "welcome"]}
"""
add(
    "whole-blocks",
    "Move whole sections together",
    "Randomization",
    "The food and service sections can change places while keeping their internal question order.",
    "Orange policy links identify the blocks that move as units. Grey arrows show authored order only.",
    BLOCKS
    + """
survey.randomize_block_order("sections", blocks)
""",
)
add(
    "nested",
    "Nested randomization",
    "Randomization",
    "Food and service sections move as units, and the two food questions are also shuffled internally.",
    "There are two independent policies: section order and question order within food.",
    BLOCKS
    + """
survey.randomize_question_order("food", ["taste", "freshness"])
survey.randomize_block_order("sections", blocks)
survey.add_question_group("speed", "welcome", "service_page")
""",
)
add(
    "allowed-orders",
    "Restrict the allowed section orders",
    "Randomization",
    "Three one-question sections use two specified orders instead of all six possible permutations.",
    "Allowed orders: food → service → value, or value → service → food. This constrains order; it does not balance counts.",
    """
    survey = Survey([rating("food", "Rate the food."), rating("service", "Rate the service."), rating("value", "Rate the value.")])
    survey.randomize_block_order("sections", {"Food": ["food"], "Service": ["service"], "Value": ["value"]},
        allowed_orders=[["Food", "Service", "Value"], ["Value", "Service", "Food"]])
""",
)
add(
    "sample",
    "A question bank with a required core",
    "Randomization",
    "Ask two of four rating questions. Overall quality is required, leaving one slot for another rating.",
    "The required question counts toward the sample size. The opening and closing questions stay outside the pool.",
    """
    survey = Survey([
        text("intro", "Think about today's visit."),
        rating("overall", "Rate the overall experience."),
        rating("food", "Rate the food."), rating("service", "Rate the service."),
        rating("value", "Rate the value."), text("closing", "Any final thoughts?"),
    ])
    survey.sample_questions(["overall", "food", "service", "value"], 2, required_questions=["overall"])
""",
)
add(
    "options",
    "Randomize inside the question",
    "Randomization",
    "A sampled menu, a separate shuffled choice with a pinned option, a reversible scale, and shuffled matrix rows.",
    "These policies change the presentation inside a question; they do not reorder the questions themselves.",
    """
    menu = QuestionMultipleChoice(question_name="menu", question_text="Which item would you add?",
        question_options=["Soup", "Salad", "Sandwich", "Other"], option_sample_size=3)
    scale = rating("rating", "How likely are you to return?")
    grid = QuestionMatrix(question_name="grid", question_text="Rate each aspect.",
        question_items=["Taste", "Freshness", "Appearance"], question_options=[1, 2, 3, 4, 5], randomize_items=True)
    pinned = choice("priority", "Which priority matters most?", ["Taste", "Price", "Convenience", "Other"])
    survey = Survey([menu, pinned, scale, grid], questions_to_randomize=["priority"], options_to_pin={"priority": ["Other"]})
    survey.randomize_scale_direction("rating")
""",
)
POLL = """activities = ["Bake bread", "Make pastries", "Brew coffee"]
machine = Machine(name="WorkshopPoll", constants={"activities": activities},
    fields={"votes": state_field(StateType.map(StateType.text(), StateType.choice(activities)), {})},
    commands={"vote": Command(inputs={"voter": StateType.text(), "activity": StateType.choice(activities)},
                              effects=(put("votes", arg("voter"), arg("activity")),))},
    view={"counts": reduce("count_by", field("votes").values())})
poll = SharedStateMap(SharedState(poll=machine)).by(current.agent.group_id).poll
q = choice("activity", "Votes so far: {{ shared_state.poll.counts }}. Which workshop would you choose?", activities)
survey = Survey([poll.read(), q, poll.vote(voter=current.agent.respondent_id, activity=q.answer)])
"""
add(
    "shared-poll",
    "Read a shared poll, then vote",
    "Shared state",
    "Each group has its own poll. Respondents read the count view before voting, then write their choice after answering.",
    "The scope comes from agent.group_id. The write uses the typed answer reference activity.answer.",
    POLL,
)
BALANCED = """machine = balanced_allocator(["Control", "Treatment"], seed="gallery")
spaces = SharedStateMap(SharedState(allocator=machine))
target = spaces.by("bakery-study").allocator
assignment = QuestionCompute(question_name="assignment", question_text="{{ shared_state.allocator.alternative }}", result_type="text")
survey = Survey([
    target.allocate(respondent_id=current.agent.respondent_id), target.read(), assignment,
    text("control", "What do you think of the current menu?"),
    text("treatment", "What do you think of the proposed menu?"),
    text("closing", "Any final comments?"),
])
survey.add_stop_rule("assignment", "{{ assignment.answer }} not in ['Control', 'Treatment']")
survey.add_skip_rule("control", "{{ assignment.answer }} != 'Control'")
survey.add_skip_rule("treatment", "{{ assignment.answer }} != 'Treatment'")
"""
add(
    "balanced",
    "Balanced treatment allocation",
    "Shared state",
    "Reserve a least-assigned condition before showing the corresponding menu question.",
    "Counts track reservations at allocation, not completed surveys. A stable respondent_id preserves the first assignment within this scope.",
    BALANCED,
)
add(
    "stratified",
    "Block on an answer in real time",
    "Shared state",
    "Ask gender first, then use that answer as the allocation scope. Each answer category has its own condition counts.",
    "The typed scope gender.answer makes the grouping explicit. Changing that answer can enter another scope; this example does not freeze a global respondent profile.",
    """
    machine = balanced_allocator(["Control", "Treatment"], seed="gallery")
    spaces = SharedStateMap(SharedState(allocator=machine))
    gender = choice("gender", "How do you describe your gender?", ["Woman", "Man", "Nonbinary", "Prefer not to answer"])
    target = spaces.by(gender.answer).allocator
    assignment = QuestionCompute(question_name="assignment", question_text="{{ shared_state.allocator.alternative }}", result_type="text")
    survey = Survey([gender,
        target.allocate(respondent_id=current.agent.respondent_id), target.read(), assignment,
        text("control", "What do you think of the current menu?"),
        text("treatment", "What do you think of the proposed menu?"),
        text("closing", "Any final comments?"),
    ])
    survey.add_stop_rule("assignment", "{{ assignment.answer }} not in ['Control', 'Treatment']")
    survey.add_skip_rule("control", "{{ assignment.answer }} != 'Control'")
    survey.add_skip_rule("treatment", "{{ assignment.answer }} != 'Treatment'")
""",
)
add(
    "machine",
    "Inside the allocation machine",
    "Shared state",
    "A companion view of the same balanced allocator: declared fields, command inputs and effects, and the respondent-facing view.",
    "This uses Machine.show_diagram(), complementing the operation timing shown by Survey.show_flow(). It shows a definition, not live counts.",
    """
    machine = balanced_allocator(["Control", "Treatment"], seed="gallery")
""",
    kind="machine",
)

from edsl.surveys.extras.survey_flow_visualization import SurveyFlowVisualization
from edsl.sharedstate.visualization import machine_graph
from edsl.utilities.graph_renderer import PydotRenderer
from edsl import Survey

for i, e in enumerate(EXAMPLES, 1):
    ns = {}
    source = COMMON + "\n" + e["code"]
    if e["category"] == "Shared state" and e["kind"] == "survey":
        source = source.replace(
            "SharedStateMap(SharedState(poll=machine))",
            'SharedStateMap(SharedState(poll=machine), state_id="gallery-poll")',
        )
        source = source.replace(
            "SharedStateMap(SharedState(allocator=machine))",
            'SharedStateMap(SharedState(allocator=machine), state_id="gallery-'
            + e["slug"]
            + '")',
        )
    exec(source, ns)
    if e["kind"] == "survey":
        s = ns["survey"]
        # Validate serialization and graph stability without making model calls.
        restored = Survey.from_dict(s.to_dict())
        mmd = SurveyFlowVisualization(s).build_graph("mermaid").render().text
        assert (
            mmd
            == SurveyFlowVisualization(restored).build_graph("mermaid").render().text
        )
        g = SurveyFlowVisualization(s).build_graph(PydotRenderer(dpi=160))
        e["count"] = f"{len(s.questions)} questions"

        ending = '\nsurvey.show_flow("' + e["slug"] + '.png", renderer="pydot")\n'
    else:
        g = machine_graph(ns["machine"], renderer="pydot", dpi=160)
        mmd = machine_graph(ns["machine"]).render().text
        e["count"] = "Machine detail"
        ending = '\nmachine.show_diagram("machine.png", renderer="pydot")\n'
    png = OUT / (e["slug"] + ".png")
    g.render().save(str(png))
    e["image"] = "data:image/png;base64," + base64.b64encode(png.read_bytes()).decode()
    e["width"], e["height"] = Image.open(png).size
    e["mermaid"] = mmd
    e["source"] = COMMON + "\n" + e["code"] + "\n" + ending

    e["number"] = f"{i:02}"
    print(e["number"], e["slug"], e["width"], e["height"], flush=True)

DATA = json.dumps(EXAMPLES).replace("</", "<\\/")
TEMPLATE = Path(__file__).with_name("template.html").read_text()
(OUT / "gallery.html").write_text(TEMPLATE.replace("/*__GALLERY_DATA__*/", DATA))
print("Saved", OUT / "gallery.html")
