"""Build an offline print test in a new directory. Retain the exact layout with its PDF."""

from pathlib import Path
import json
from uuid import uuid4
from pydantic import BaseModel
from edsl import Survey
from edsl.questions.register_questions_meta import RegisterQuestionsMeta
from edsl.surveys.paper import render_paper
from edsl.surveys.paper_fields import EXTENDED


class Visit(BaseModel):
    name: str
    guests: int
    activity: str


def study():
    classes = RegisterQuestionsMeta.question_types_to_classes()
    questions = []

    def add(kind, text, **kwargs):
        name = kwargs.pop("name", kind)
        questions.append(
            classes[kind](
                question_name="test_" + name,
                question_text=f"{kind}   /   {text}",
                **kwargs,
            )
        )

    add(
        "survey_message",
        "Help plan a Saturday at the library. Make up your answers, including contact details. Try every question and leave the four corner marks clear.",
    )
    add(
        "dropdown",
        "Which branch should host the event?",
        question_options=["Riverside", "Hilltop", "Market Square", "East End"],
    )
    add(
        "top_k",
        "Which two sessions would you attend?",
        question_options=[
            "Poetry reading",
            "Bookbinding",
            "Local history",
            "Comics workshop",
            "Story hour",
        ],
        min_selections=2,
        max_selections=2,
    )
    add(
        "rank",
        "Which spaces should we improve first?",
        question_options=["Reading room", "Courtyard", "Cafe", "Computer lab"],
        num_selections=3,
    )
    add(
        "matrix",
        "How useful would each service be?",
        question_items=["Bike parking", "Child care", "Free shuttle"],
        question_options=[1, 2, 3, 4, 5],
        option_labels={1: "Not useful", 5: "Very useful"},
    )
    add(
        "checkbox_matrix",
        "When could you volunteer?",
        question_items=["Setup", "Welcome desk", "Cleanup"],
        question_options=["Morning", "Midday", "Evening"],
        min_selections=1,
        max_selections=2,
    )
    add(
        "matrix_with_text",
        "Rate these activities. Add a note for the last one.",
        question_items=["Author talk", "Poetry walk", "Book swap"],
        question_options=[1, 2, 3, 4, 5],
        option_labels={1: "Poor", 5: "Great"},
        items_with_text=["Book swap"],
    )
    add("url", "Invent a page on https://example.org for the event.")
    add(
        "multiple_choice_with_other",
        "How would you get there? Try the Other option.",
        question_options=["Walk", "Drive", "Bus"],
        other_option_text="Other",
    )
    add(
        "checkbox_with_other",
        "Choose drinks. Include an Other item.",
        question_options=["Tea", "Coffee", "Water"],
        other_option_text="Other",
        min_selections=1,
        max_selections=3,
    )
    add(
        "numerical",
        "How many hours would you stay? Decimals are welcome.",
        min_value=0,
        max_value=12,
    )
    add("email", "Invent an address ending in @example.org.")
    add(
        "numerical_range",
        "Give a price range in dollars for a used book.",
        min_value=0,
        max_value=100,
    )
    add(
        "numerical",
        "Estimate the total number of visitors.",
        name="digits",
        min_value=0,
        max_value=999,
    )
    add("date", "Pick a date for the event.")
    add("date_time", "When should the planning call start? Use an offset like -05:00.")
    add(
        "list",
        "Name up to two books you would bring.",
        min_list_items=1,
        max_list_items=2,
    )
    add(
        "dict",
        "Invent a workshop for the afternoon.",
        answer_keys=["title", "minutes", "seats"],
        value_types=["str", "int", "int"],
    )
    add(
        "extract",
        "Mira Chen will teach map reading in the Oak Room.",
        answer_template={"speaker": "Example name", "room": "Example room"},
    )
    add(
        "pydantic",
        "Leo Park will bring 2 guests to the poetry walk.",
        pydantic_model=Visit,
    )
    add(
        "budget",
        "Divide $100 among these activities.",
        question_options=["Supplies", "Refreshments", "Publicity", "Guest speakers"],
        budget_sum=100,
    )
    add(
        "demand",
        "How many raffle tickets would you buy at each price?",
        prices=[1, 2, 3, 5],
    )
    add(
        "distribution",
        "What is the chance of each attendance level?",
        question_options=[
            "Under 50 visitors",
            "50 to 99 visitors",
            "100 or more visitors",
        ],
    )
    add(
        "edit",
        "Proofread the following announcement. Try marking the changes directly on the printed passage.",
        text_to_edit="The library are opening its courtyard on Saturday. You can borrow books until until 8 pm. Please your bring library card. Meet us the front desk for a free tour.",
    )
    add(
        "markdown",
        "Draft a short event listing. Start a heading with # and use a dash for each bullet.",
    )
    add(
        "side_by_side",
        "Describe your visits.",
        question_items=["Reading room", "Courtyard"],
        question_columns=[
            {
                "kind": "radio",
                "key": "days",
                "label": "Visits",
                "options": ["Weekly", "Monthly"],
                "required": True,
            },
            {
                "kind": "number",
                "key": "time",
                "label": "Duration",
                "fields": [{"key": "mins", "label": "Minutes"}],
            },
        ],
    )
    add(
        "drawing",
        "Sketch how attendance changes over the day.",
        background="cartesian",
        x_range=[8, 18],
        y_range=[0, 100],
        x_label="Hour",
        y_label="People",
    )
    assert {q.question_type for q in questions} == EXTENDED
    return Survey(questions)


def build(folder):
    folder.mkdir(parents=True, exist_ok=True)
    package = folder / "library.ep"
    if package.exists():
        raise FileExistsError(
            "Keep the existing PDF paired with its layout. Use a new folder."
        )
    study().git.save(
        package, message="Add offline paper format exercise", sync_coop=False
    )
    survey = Survey.git.load(package)
    schema = {
        "survey": {
            "paper": {
                "collection_instructions": "Local test only. Send back full-page photos or scans. No QR upload is needed."
            }
        },
        "questions": {
            "test_digits": {"paper": {"digits": 3}},
            "test_edit": {"paper": {"writing_lines": 5}},
        },
    }
    code = "LOCAL-" + uuid4().hex
    data, layout = render_paper(
        survey,
        title="Library day   /   Paper test",
        code=code,
        packets=1,
        humanize_schema=schema,
    )
    assert not layout.get("online") and not layout["warnings"]
    (folder / "library-test.pdf").write_bytes(data)
    (folder / "layout.json").write_text(
        json.dumps(dict(layout=layout, code=code, schema=schema), indent=2)
    )
    for f in layout["fields"]:
        print(f["page"], f["name"])


if __name__ == "__main__":
    import sys

    build(Path(sys.argv[1]) if len(sys.argv) > 1 else Path("paper-library-test"))
