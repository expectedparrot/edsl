import json

import pytest

from edsl import Model, Question, QuestionSideBySide, Scenario, Survey
from edsl.questions.exceptions import (
    QuestionAnswerValidationError,
    QuestionCreationValidationError,
)


def table():
    return Question(
        "side_by_side",
        question_name="visit",
        question_text="Describe each visit.",
        question_items=["First", "Second"],
        question_columns=[
            {
                "key": "time",
                "label": "Time",
                "kind": "number",
                "fields": [
                    {"key": "h", "label": "Hours"},
                    {"key": "m", "label": "Minutes"},
                ],
                "required": True,
            },
            {
                "key": "travel",
                "label": "Travel",
                "kind": "checkbox",
                "options": ["Bus", "Rail"],
            },
            {
                "key": "cost",
                "label": "Cost",
                "kind": "dropdown",
                "options": ["Low", "High"],
            },
            {
                "key": "notes",
                "label": "",
                "kind": "text",
                "fields": [{"key": "why", "label": "Reason"}],
            },
        ],
    )


def test_package_prompt_and_model_run(tmp_path):
    q = table()
    path = str(tmp_path / "table.ep")
    Survey([q]).save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    assert survey.questions[0].to_dict() == q.to_dict()
    answers = {
        "First": {"time": {"h": 0, "m": 0.5}, "travel": ["Bus", "Rail"], "cost": "Low"},
        "Second": {"time": {"h": 1, "m": 0}, "notes": {"why": "school"}},
    }
    job = survey.by(Model("test", canned_response=json.dumps(answers)))
    results = job.run(
        disable_remote_inference=True, disable_remote_cache=True, cache=False
    )
    assert results.select("answer.visit").to_list() == [answers]
    prompt = results.select("prompt.visit_user_prompt").to_list()[0]
    assert all(
        word in str(prompt)
        for word in ["Second", "Travel", "Rail", "Minutes", "required"]
    )
    assert (
        'type="checkbox"' in q.question_html_content
        and "<select " in q.question_html_content
    )


@pytest.mark.parametrize(
    "row",
    [
        {},
        {"time": {"h": 0}},
        {"time": {"h": 0, "m": True}},
        {"time": {"h": float("nan"), "m": 0}},
        {"time": {"h": 0, "m": 0}, "cost": "Bus"},
        {"time": {"h": 0, "m": 0}, "travel": ["Rail", "Rail"]},
        {"time": {"h": 0, "m": 0}, "travel": "Rail"},
        {"time": {"h": 0, "m": 0}, "notes": {"bogus": "x"}},
        {"time": {"h": 0, "m": 0}, "bogus": "x"},
    ],
)
def test_invalid_cells(row):
    q = table()
    answer = q._simulate_answer()["answer"]
    answer["First"] = row
    with pytest.raises(QuestionAnswerValidationError):
        q._validate_answer({"answer": answer})


@pytest.mark.parametrize(
    "column, blank",
    [
        ({"kind": "radio", "options": ["A"]}, ""),
        ({"kind": "dropdown", "options": ["A"]}, None),
        ({"kind": "checkbox", "options": ["A"]}, []),
        ({"kind": "text", "fields": [{"key": "f", "label": "F"}]}, {"f": " "}),
        ({"kind": "number", "fields": [{"key": "f", "label": "F"}]}, {}),
    ],
)
def test_a_required_cell_cannot_be_blank(column, blank):
    q = table()
    q.question_columns = [{"key": "x", "label": "X", "required": True, **column}]
    answer = q._simulate_answer()["answer"]
    assert q._validate_answer({"answer": answer})["answer"] == answer
    answer["First"] = {"x": blank}
    with pytest.raises(QuestionAnswerValidationError):
        q._validate_answer({"answer": answer})


def test_column_keys_are_distinct_and_cell_requirements_are_independent():
    q = QuestionSideBySide.example()
    with pytest.raises(QuestionCreationValidationError):
        q.question_columns = q.question_columns * 2
    with pytest.raises(QuestionCreationValidationError):
        q.question_columns = [
            {"key": "x", "label": "X", "kind": "text", "options": ["X"]}
        ]
    q.question_columns = [
        {
            "key": "notes",
            "label": "",
            "kind": "text",
            "fields": [{"key": "a", "label": "A"}, {"key": "b", "label": "B"}],
        }
    ]
    assert q._validate_answer({"answer": {}})["answer"] == {}
    answer = {"Walking": {"notes": {"b": "ok"}}}
    assert q._validate_answer({"answer": answer})["answer"] == answer


def run(question, reply, scenario=None):
    job = question.by(scenario) if scenario is not None else question
    results = job.by(Model("test", canned_response=reply)).run(
        disable_remote_inference=True,
        disable_remote_cache=True,
        cache=False,
        print_exceptions=False,
    )
    return results


ANSWERS = {
    "First": {"time": {"h": 0, "m": 0.5}, "travel": ["Bus"]},
    "Second": {"time": {"h": 1, "m": 0}},
}


@pytest.mark.parametrize(
    "reply, comment",
    [
        (json.dumps(ANSWERS, indent=2), None),
        (json.dumps(ANSWERS, indent=2) + "\nCOMMENT: Both by bus.", "Both by bus."),
        (json.dumps(ANSWERS, indent=2) + "\nBoth by bus.", "Both by bus."),
        ("```json\n" + json.dumps(ANSWERS, indent=2) + "\n```", None),
    ],
)
def test_an_answer_over_several_lines_is_read_whole(reply, comment):
    results = run(table(), reply)
    assert results.select("answer.visit").to_list() == [ANSWERS]
    assert results.select("comment.visit_comment").to_list() == [comment]


def test_scenario_values_in_columns_are_filled_in_and_accepted():
    q = QuestionSideBySide(
        question_name="pick",
        question_text="Pick for {{ scenario.place }}.",
        question_items=["Walking"],
        question_columns=[
            {
                "key": "colour",
                "label": "{{ scenario.noun }}",
                "kind": "radio",
                "options": ["{{ scenario.color }}", "Blue"],
                "required": True,
            },
            {
                "key": "trip",
                "label": "Trip",
                "kind": "text",
                "fields": [
                    {"key": "{{ scenario.noun }}", "label": "{{ scenario.noun }}"}
                ],
            },
        ],
    )
    scenario = Scenario({"place": "home", "noun": "Colour", "color": "Red"})
    answer = {"Walking": {"colour": "Red", "trip": {"{{ scenario.noun }}": "Short"}}}
    results = run(q, json.dumps(answer), scenario)
    assert results.select("answer.pick").to_list() == [answer]
    prompt = str(results.select("prompt.pick_user_prompt").to_list()[0])
    assert "Red" in prompt and "Colour" in prompt
    # Keys are left as they are: answers are stored by key.
    rendered = q.render(scenario).question_columns
    assert rendered[0]["key"] == "colour"
    assert rendered[1]["fields"] == [{"key": "{{ scenario.noun }}", "label": "Colour"}]


def test_apply_function_reaches_the_columns():
    q = table().apply_function(lambda value: value.upper())
    assert q.question_columns[1]["label"] == "TRAVEL"
    assert q.question_columns[1]["options"] == ["BUS", "RAIL"]
    assert q.question_columns[0]["fields"][0] == {"key": "h", "label": "HOURS"}
    assert q.question_columns[0]["key"] == "time"
