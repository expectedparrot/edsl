import json

import pytest
from edsl import Survey
from edsl.coop.coop_humanize_schema import validate_humanize_schema
from edsl.coop.exceptions import HumanizeSchemaValidationError
from edsl.interop.qsf import import_qsf
from test_qsf_import import instrument


def passage():
    data = instrument()
    raw = data["SurveyElements"][0]["Payload"]
    raw.update(
        QuestionType="HL", Selector="Text", QuestionText="<h3>Highlight</h3>Which words?",
        HighlightText="Hi 🐝\nHi", ChoiceOrder=[9, 5, 2],
        Choices={
            "9": dict(WordIndex=0, WordLength=2, Word="Hi", Display="1: Hi"),
            "5": dict(WordIndex=3, WordLength=2, Word="🐝", Display="2: 🐝"),
            "2": dict(WordIndex=6, WordLength=2, Word="Hi", Display="3: Hi"),
        },
        Answers={
            "7": dict(Display="Clear", TextColor="#000000", BGColor="#aaeeff"),
            "1": dict(Display="Confusing", TextColor="#ffffff", BGColor="#222222"),
        },
        AnswerOrder=[1, 7], WordChoiceIds=[], ExcludedWords=[],
        Validation={"Settings": {"Type": "ChoiceRange", "MinChoices": "1", "MaxChoices": None}},
    )
    return data, raw


def test_highlight_keeps_occurrences_categories_and_limits():
    data, raw = passage()
    result = import_qsf(data)
    survey = Survey.from_dict(json.loads(json.dumps(result.survey.to_dict())))
    schema = result.humanize_schema
    validate_humanize_schema(survey, schema)
    question = survey["feedback"]
    assert raw["HighlightText"] in str(question.question_presentation)
    assert question.question_options == ["Confusing", "Clear", "Unmarked"]
    assert question.question_items == ["1: Hi", "2: 🐝", "3: Hi"]
    assert (question.min_non_neutral, question.max_non_neutral) == (1, 3)
    entry = schema["questions"]["feedback"]
    assert not entry["optional"]
    spec = entry["text_highlight"]
    assert spec["colors"]["Clear"] == dict(foreground="#000000", background="#aaeeff")
    assert spec["parts"] == [
        {"row": "1: Hi", "text": "Hi"}, " ", {"row": "2: 🐝", "text": "🐝"},
        "\n", {"row": "3: Hi", "text": "Hi"},
    ]
    selection = {"1: Hi": "Clear", "2: 🐝": "Unmarked", "3: Hi": "Confusing"}
    assert question._validate_answer({"answer": selection})["answer"] == selection
    spec["parts"].reverse()
    with pytest.raises(HumanizeSchemaValidationError):
        validate_humanize_schema(survey, schema)


@pytest.mark.parametrize("change", [
    {"WordChoiceIds": [9]}, {"ExcludedWords": [2]}, {"Configuration": {"AutoStopWords": True}},
    {"HighlightText": "Hi 🐝\nNo"}, {"AnswerOrder": [7, 7]}, {"HighlightText": "Hi 🐝\nHi?"},
    {"ChoiceOrder": [2, 9, 5]}, {"Validation": {"Settings": {"Type": "CustomValidation"}}},
    {"Randomization": {"Type": "All"}}, {"AnswerOrder": []},
])
def test_unsupported_highlights_stay_visible_in_review(change):
    data, raw = passage()
    raw.update(change)
    result = import_qsf(data)
    assert "feedback" not in result.survey.question_names
    assert any(d.feature == "HL" for d in result.diagnostics)


def test_cli_highlight_source_ids(tmp_path):
    from click.testing import CliRunner
    from edsl.__main__ import app

    data, raw = passage()
    raw.pop("Validation")
    path = tmp_path / "passage.qsf"
    path.write_text(json.dumps(data))
    runner = CliRunner()
    result = runner.invoke(app, [
        "surveys", "import-qsf", str(path), "--output", str(tmp_path / "survey.ep"),
    ])
    assert result.exit_code == 0, result.output
    receipt = json.loads(result.output)["data"]
    info = receipt["text_highlights"]["feedback"]
    assert info["words"]["2"] == "3: Hi" and info["categories"]["7"] == "Clear"
    assert info["minimum"] == 0 and info["unmarked"] == "Unmarked"
    guide = runner.invoke(app, receipt["text_highlight_guide"].split()[1:])
    assert guide.exit_code == 0 and "min_non_neutral" in guide.output
