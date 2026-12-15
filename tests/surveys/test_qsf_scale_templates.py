"""Empty scales are reusable only after an explicit row binding."""

from copy import deepcopy
import json

import pytest

from edsl.interop.qsf import import_qsf, restore_scale_rows
from tests.surveys.test_qsf_native_randomization import instrument


def example(matrix=False, **changes):
    data = instrument([("intro",), ("old",)])
    elements = data["SurveyElements"]
    elements[-1]["Payload"]["Flow"].pop()
    elements[-2]["Payload"][1]["Type"] = "Trash"
    q = elements[1]["Payload"]
    q.update(QuestionText="How often?", Choices=[], ChoiceOrder=[])
    if matrix:
        q.update(
            QuestionType="Matrix", Selector="Likert", SubSelector="SingleAnswer",
            Answers={"2": {"Display": "Never"}, "9": {"Display": "Often"}},
            AnswerOrder=[9, 2],
        )
    else:
        q.update(
            QuestionType="Slider", Selector="HSLIDER",
            Configuration=dict(
                CSSliderMin=-10, CSSliderMax=10, NumDecimals="0", GridLines=4,
                CustomStart=True, SliderStartPositions={"x1": 0.75, "2": 0},
            ),
            Labels={"1": {"Display": "Low"}, "2": {"Display": "High"}},
            Validation={"Settings": {"Type": "None", "ForceResponse": "ON"}},
        )
    q.update(changes)
    return data


@pytest.mark.parametrize("matrix", [True, False])
def test_restore_separate_scale_after_json_round_trip(matrix):
    data = example(matrix)
    original = deepcopy(data)
    report = import_qsf(data, include_archived_questions=True)
    assert report.survey.to_dict() == import_qsf(data).survey.to_dict()
    bank = report.archived_questions
    assert not bank.survey.questions and bank.questions[0]["edsl_names"] == []
    saved = json.loads(json.dumps(bank.scale_templates))["QIDold"]
    restored = restore_scale_rows(saved, {"2": "First", "x1": "Second"})
    assert data == original and saved == original["SurveyElements"][1]["Payload"]
    items = restored.survey.questions
    if matrix:
        item, = items
        assert item.question_items == ["First", "Second"]
        assert item.question_options == ["Often", "Never"]
    else:
        assert [q.question_text for q in items] == ["How often?\nFirst", "How often?\nSecond"]
        for item, start in zip(items, [-10, 5], strict=True):
            settings = restored.humanize_schema["questions"][item.question_name]
            assert settings["optional"] is False
            assert settings["format"]["labels"] == ["Low", "High"]
            assert settings["format"]["initial_position"] == start
            assert "default_value" not in settings["format"]


@pytest.mark.parametrize("changes", [
    {"DynamicChoices": {"Locator": "q://QIDintro"}},
    {"ChoiceOrder": ["4"]}, {"DisplayLogic": {"Type": "BooleanExpression"}},
    {"QuestionText": "${e://Field/x}"}, {"QuestionText": "&#123;{ scenario.key }}"},
    {"Validation": {"Settings": {"Type": "CustomValidation"}}},
])
def test_unresolved_rows_and_conditions_are_not_templates(changes):
    result = import_qsf(example(**changes), include_archived_questions=True)
    assert not result.archived_questions.scale_templates


def test_live_unused_and_repeated_placements_are_not_templates():
    for scope in ("live", "unused", "duplicate"):
        data = example()
        elements = data["SurveyElements"]
        block = elements[-2]["Payload"][1]
        if scope == "duplicate":
            block["BlockElements"] *= 2
        else:
            block["Type"] = "Standard"
            if scope == "live":
                elements[-1]["Payload"]["Flow"].append({"Type": "Block", "ID": block["ID"]})
        report = import_qsf(data, include_archived_questions=True)
        assert not report.archived_questions.scale_templates


@pytest.mark.parametrize("rows", [{}, {"3": ""}, {"x": "{{bad}}"}, {"a": "A", "b": "A"}, {"a.b": "B"}])
def test_invalid_row_bindings_fail_closed(rows):
    with pytest.raises(ValueError):
        restore_scale_rows(example()["SurveyElements"][1]["Payload"], rows)


def test_cli_keeps_template_out_of_the_live_package(tmp_path):
    from tests.test_cli_qsf import invoke

    path = tmp_path / "source.qsf"
    path.write_text(json.dumps(example()))
    result, receipt = invoke(path, tmp_path / "live.ep", "--include-archived-questions")
    assert result.exit_code == 0, result.output
    assert "qualtrics-migration.md" in receipt["data"]["scale_restoration_guide"]
    document = json.loads((tmp_path / "live.ep.qsf-report.json").read_text())
    assert document["archived_questions"]["scale_templates"]["QIDold"]["Choices"] == []
