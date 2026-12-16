"""Paper proofs, marked copies and physical-to-logical answer contracts."""

import json

import pytest

from edsl import (
    QuestionDropdown,
    QuestionFreeText,
    QuestionInterview,
    QuestionNumerical,
    Survey,
)
from edsl.questions.register_questions_meta import RegisterQuestionsMeta
from edsl.surveys.paper import paper_split, render_paper
from edsl.surveys.paper_fields import (
    EXTENDED,
    join_answer,
    physical_fields,
    split_answer,
)
from edsl.surveys.paper_fill import fill_pdf

pytest.importorskip("reportlab")
reader = pytest.importorskip("PyPDF2").PdfReader


CASES = {
    "budget": [25, 0, 50, 25],
    "checkbox_matrix": {
        "Monday": ["Cooking"],
        "Tuesday": [],
        "Wednesday": ["Exercise", "Reading"],
    },
    "checkbox_with_other": ["Pizza", "Other: Eggs", "Other: Beans, red"],
    "date": "2026-08-01",
    "date_time": "2026-05-20T12:00:00-04:00",
    "demand": [4, 3, 1, 0],
    "dict": {
        "title": "Cocoa",
        "ingredients": ["Milk", "Cocoa"],
        "instructions": "Heat.",
        "num_ingredients": 2,
    },
    "distribution": {"a": 0.33, "b": 0.67, "c": 0},
    "dropdown": ["Boston"],
    "edit": "Our product helps teams decide faster.",
    "email": "researcher@example.org",
    "extract": {"name": "Moby Dick", "profession": "Truck driver"},
    "list": ["Milk", "Eggs"],
    "markdown": "# Name",
    "matrix": {
        "No children": 1,
        "1 child": 3,
        "2 children": 4,
        "3 or more children": 5,
    },
    "matrix_with_text": {
        "Speed": 3,
        "Quality": 4,
        "Support": {"choice": 5, "text": "Helpful."},
    },
    "multiple_choice_with_other": "Other (please specify): Excited",
    "numerical": 23.5,
    "numerical_range": {"min": 0, "max": 15},
    "pydantic": {"name": "Alice", "age": 28, "occupation": "Developer"},
    "rank": ["Salad", "Pizza"],
    "survey_message": "continued",
    "top_k": ["apple", "banana"],
    "url": "https://example.org",
}


def example(kind):
    if kind == "dropdown":
        return QuestionDropdown(
            question_name="city",
            question_text="Which city?",
            question_options=["Boston", "Chicago"],
        )
    return RegisterQuestionsMeta.question_types_to_classes()[kind].example()


@pytest.mark.parametrize("kind", sorted(CASES))
def test_complete_question_roundtrip(kind, tmp_path):
    assert set(CASES) == EXTENDED
    q = example(kind)
    study = Survey([q])
    before = study.to_dict()
    data, layout = render_paper(study, code="EP1:local", packets=2)
    assert not layout.get("online") and layout["page_count"] == 1
    (field,) = json.loads(json.dumps(layout["fields"]))
    assert field["kind"] == kind
    parts = list(physical_fields([field]))
    answer = CASES[kind]
    values = split_answer(field, answer)
    assert len(parts) == len(values)
    scans = {part["name"]: v for part, v in zip(parts, values)}
    assert join_answer(field, scans) == answer
    if kind == "date_time":
        scans[parts[-1]["name"]] = "-4:00"
        assert join_answer(field, scans) == answer
    assert study.to_dict() == before
    path = tmp_path / "source.pdf"
    path.write_bytes(data)
    marked = tmp_path / "marked.pdf"
    assert fill_pdf(path, [{q.question_name: answer}, {}], marked)["sheets"] == 2
    pdf, _ = render_paper(
        study, fillable=True, humanize_schema={"survey": {"paper": {"page_size": "a4"}}}
    )
    path.write_bytes(pdf)
    proof = reader(str(path))
    assert bool(proof.get_fields()) == bool(parts)
    if kind == "edit":
        text = proof.pages[0].extract_text()
        assert q.text_to_edit in text and "proofreading marks" in text
        assert parts[0]["passage_box"][3] < parts[0]["box"][1]
    for p in parts:
        assert p["page"] == 1
        if p["options"]:
            assert len(p["bubbles"]) == len(p["options"])
            assert all(88 <= x <= 553 and 133 <= y <= 735 for x, y in p["bubbles"])
        else:
            left, top, right, bottom = p["box"]
            assert 88 <= left < right <= 553 and 133 <= top < bottom <= 735


def test_split_at_dynamic_or_unsupported_question():
    tail = QuestionFreeText.example()
    dynamic = QuestionNumerical(
        question_name="count", question_text="How many {{ item }}?"
    )
    first = example("matrix")
    for middle in [dynamic, QuestionInterview.example(), QuestionDropdown.example()]:
        study = Survey([first, middle, tail])
        assert paper_split(study, {}) == [middle.question_name, tail.question_name]
        with pytest.raises(ValueError, match="cannot be printed"):
            paper_split(
                study, {"survey": {"paper": {"modes": {middle.question_name: "paper"}}}}
            )
    assert paper_split(Survey([first, example("numerical"), tail]), {}) == []


def test_digit_grid_and_invalid_marks():
    q = example("numerical")
    study = Survey([q])

    def grid(digits):
        return render_paper(
            study, humanize_schema={"questions": {"age": {"paper": {"digits": digits}}}}
        )[1]["fields"][0]

    field = grid(3)
    assert split_answer(field, 7) == [0, 0, 7]
    assert join_answer(field, {"age.1": 0, "age.2": 0, "age.3": 7}) == 7
    with pytest.raises(ValueError, match="every digit"):
        join_answer(field, {"age.1": None, "age.2": 0, "age.3": 7})
    for invalid in [1000, -1, 1.5]:
        with pytest.raises(ValueError):
            split_answer(field, invalid)
    with pytest.raises(ValueError):
        grid(0)


@pytest.mark.parametrize(
    "kind,marks",
    [
        ("top_k", [["apple"]]),
        ("rank", [1, 1, None, None]),
        ("numerical_range", ["2", None]),
        ("numerical", ["NaN"]),
        ("checkbox_with_other", [["Other"], None]),
        ("multiple_choice_with_other", ["Good", "Unexpected"]),
    ],
)
def test_review_ambiguous_responses(kind, marks):
    field = render_paper(Survey([example(kind)]))[1]["fields"][0]
    with pytest.raises(ValueError):
        join_answer(field, {p["name"]: v for p, v in zip(field["parts"], marks)})


def test_card_and_packet(tmp_path):
    survey = Survey([example("rank"), example("numerical")])
    pdf, layout = render_paper(
        survey,
        code="EP1:mock",
        humanize_schema={"survey": {"paper": {"page_size": "a5"}}},
    )
    assert layout["page_count"] == 1
    source = tmp_path / "proof.pdf"
    source.write_bytes(pdf)
    fill_pdf(source, {"rank_foods": ["Pizza", "Soup"], "age": 7}, tmp_path / "out.pdf")
    with pytest.raises(ValueError, match="exceeds"):
        render_paper(
            Survey([example("list"), example("rank"), example("budget")]),
            humanize_schema={"survey": {"paper": {"page_size": "4x6"}}},
        )


def test_dropdown_rejects_indistinguishable_printed_labels():
    q = QuestionDropdown(
        question_name="city",
        question_text="Where?",
        question_options=["Montréal", "Montre\u0301al"],
    )
    with pytest.raises(ValueError, match="Two options in city look identical"):
        render_paper(Survey([q]), code="EP1:example")
