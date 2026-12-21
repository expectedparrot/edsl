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
    "drawing": {"strokes": [{"points": [[1, 2], [3, 4]]}]},
    "side_by_side": {
        "Walking": {"frequency": "Daily", "distance": {"km": 3}},
        "Cycling": {"frequency": "Weekly"},
    },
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
        study, fillable=True, humanize_schema={"survey": {"paper": {"print_defaults": {"page_size": "a4"}}}}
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
        humanize_schema={"survey": {"paper": {"print_defaults": {"page_size": "a5"}}}},
    )
    assert layout["page_count"] == 1
    source = tmp_path / "proof.pdf"
    source.write_bytes(pdf)
    fill_pdf(source, {"rank_foods": ["Pizza", "Soup"], "age": 7}, tmp_path / "out.pdf")
    with pytest.raises(ValueError, match="exceeds"):
        render_paper(
            Survey([example("list"), example("rank"), example("budget")]),
            humanize_schema={"survey": {"paper": {"print_defaults": {"page_size": "4x6"}}}},
        )


def test_dropdown_rejects_indistinguishable_printed_labels():
    q = QuestionDropdown(
        question_name="city",
        question_text="Where?",
        question_options=["Montréal", "Montre\u0301al"],
    )
    with pytest.raises(ValueError, match="Two options in city look identical"):
        render_paper(Survey([q]), code="EP1:example")


def _layout(q, settings):
    return render_paper(
        Survey([q]), humanize_schema={"questions": {q.question_name: settings}}
    )[1]["fields"][0]


def test_slider_does_not_round_or_change_resolution():
    q = QuestionNumerical(question_name="value", question_text="Value?")

    def ticks(step):
        field = _layout(
            q,
            {
                "paper": {"layout": "bubbles"},
                "format": {"type": "slider", "min": -0.1, "max": 0.44, "step": step},
            },
        )
        return field["parts"][0]["options"]

    assert ticks(0.1) == [-0.1, 0, 0.1, 0.2, 0.3, 0.4]
    with pytest.raises(ValueError, match="120"):
        ticks(0.00001)
    digits = _layout(q, {"format": {"type": "slider"}, "paper": {"digits": 2}})
    assert split_answer(digits, 7) == [0, 7]
    dense = _layout(
        q, {"format": {"type": "slider", "step": 0.01}, "paper": {"layout": "lines"}}
    )
    assert "box" in dense["parts"][0]


def test_boxes_and_grid_are_distinct(tmp_path):
    q = QuestionFreeText(question_name="note", question_text="Show your work.")

    def settings(layout):
        return {"paper": {"layout": layout, "writing_lines": 6}}

    grid = _layout(q, settings("grid"))["parts"][0]
    assert grid["box"][3] - grid["box"][1] == 6 * 21
    assert grid["grid_pitch"] == 14
    assert "cells" not in grid
    assert "parts" not in _layout(q, settings("lines"))
    phone = _layout(q, settings("phone"))
    assert join_answer(phone, {"note": "+4400100"}) == "+4400100"
    with pytest.raises(ValueError, match="unclear"):
        join_answer(phone, {"note": "+440[unclear]00"})
    pdf, layout = render_paper(
        Survey([q]), humanize_schema={"questions": {"note": settings("boxes")}}
    )
    source = tmp_path / "proof.pdf"
    source.write_bytes(pdf)
    cells = layout["fields"][0]["parts"][0]["cells"]
    with pytest.raises(ValueError, match="exceeds"):
        fill_pdf(source, {"note": "X" * (len(cells) + 1)}, tmp_path / "over.pdf")


def test_handwritten_rank_checks_duplicates():
    field = _layout(example("rank"), {"paper": {"layout": "boxes"}})
    values = {
        part["name"]: v for part, v in zip(field["parts"], ["1", "1", None, None])
    }
    with pytest.raises(ValueError, match="exactly once"):
        join_answer(field, values)


def test_named_plots_and_reference_geometry():
    from edsl import QuestionDrawing

    q = QuestionDrawing.example_named()
    field = _layout(q, {})
    answer = q._simulate_answer()["answer"]
    values = dict(zip([p["name"] for p in field["parts"]], split_answer(field, answer)))
    assert join_answer(field, values) == answer
    locked = QuestionDrawing(
        "curve",
        "Sketch another curve.",
        initial_lines=[{"name": "baseline", "points": [[0, 0], [100, 100]]}],
    )
    assert paper_split(Survey([locked]), {}) == ["curve"]


def test_slider_line_is_compact_and_review_checks_step():
    q = QuestionNumerical(question_name="value", question_text="Value?")
    field = _layout(
        q, {"format": {"type": "slider", "min": -1, "max": 1, "step": 0.001}}
    )
    part = field["parts"][0]
    assert "scale_line" in part and not part["bubbles"]
    assert part["axis"]["intervals"] == 2000
    assert join_answer(field, {"value": "-0.113"}) == -0.113
    with pytest.raises(ValueError):
        join_answer(field, {"value": "-0.1135"})
    with pytest.raises(ValueError):
        join_answer(field, {"value": "1.001"})


def test_bracket_requires_bounds_and_valid_endpoints(tmp_path):
    from edsl import QuestionNumericalRange

    q = QuestionNumericalRange(
        question_name="range_estimate", question_text="Estimate the range."
    )
    with pytest.raises(ValueError, match="bounds"):
        _layout(q, {"paper": {"layout": "bracket"}})
    cfg = {"paper": {"layout": "bracket", "min": -1, "max": 1, "step": 0.25}}
    schema = {"questions": {q.question_name: cfg}}
    data, layout = render_paper(Survey([q]), humanize_schema=schema)
    field = layout["fields"][0]
    low, high = field["parts"]
    assert low["scale_line"] == high["scale_line"]
    assert join_answer(field, {low["name"]: "-0.25", high["name"]: "0.5"}) == {
        "min": -0.25,
        "max": 0.5,
    }
    source = tmp_path / "scale.pdf"
    source.write_bytes(data)
    for a, b in [(0, -1), (None, 1), (0, 0.12), (0, 2)]:
        with pytest.raises(ValueError):
            fill_pdf(
                source, {q.question_name: {"min": a, "max": b}}, tmp_path / "bad.pdf"
            )
        with pytest.raises(ValueError):
            join_answer(field, {low["name"]: a, high["name"]: b})
