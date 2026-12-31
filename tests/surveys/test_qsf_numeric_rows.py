"""Numeric boxes can have per-row bounds and an informational total."""

from copy import deepcopy
import json

import pytest

from edsl import Survey
from edsl.coop.coop_humanize_schema import validate_humanize_schema, HumanizeSchemaValidationError
from edsl.interop.qsf import import_qsf
from edsl.questions.exceptions import QuestionAnswerValidationError
from tests.surveys.test_qsf_native_randomization import instrument, shuffle


def numbers(*, randomized=False, bounded=False, layout="VRTL"):
    source = instrument([["trips"], ["other"]])
    q = source["SurveyElements"][0]["Payload"]
    q.update(
        QuestionType="CS", Selector=layout, SubSelector="TX", QuestionText="Time spent travelling",
        Choices={"2": {"Display": "Train"}, "7": {"Display": "Bus"}}, ChoiceOrder=[7, 2],
        ClarifyingSymbolType="After", ClarifyingSymbol="minutes",
        Configuration={"CSSliderMin": "0", "CSSliderMax": 90},
        Validation={"Settings": {"Type": "None", "EnforceRange": "ON" if bounded else "OFF",
                                 "ChoiceTotal": "100"}},
    )
    if randomized:
        q["Randomization"] = {"Type": "All"}
    return source


@pytest.mark.parametrize("layout", ["VR", "HR", "VRTL"])
@pytest.mark.parametrize("bounded", [True, False])
def test_independent_boxes_ignore_stale_total_and_inactive_bounds(tmp_path, layout, bounded):
    data = numbers(layout=layout, bounded=bounded)
    original = deepcopy(data)
    report = import_qsf(data)
    assert not report.diagnostics and data == original
    path = str(tmp_path / "time.ep")
    report.as_survey(strict=True).git.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    assert report.questions[0]["numeric_rows"] == {"7": "trips_7", "2": "trips_2"}
    assert survey.question_names == ["trips_7", "trips_2", "other"]
    assert survey.next_group(answers={})["question_names"] == ["trips_7", "trips_2"]
    schema = report.humanize_schema
    validate_humanize_schema(survey, schema)
    for key, label in (("7", "Bus"), ("2", "Train")):
        name = "trips_" + key
        item = survey[name]
        assert item.question_type == "numerical" and label in item.question_text
        assert schema["questions"][name] == {
            "optional": True, "format": {
                "type": "numeric_row", "group": "trips", "heading": "Time spent travelling",
                "label": label, "prefix": "", "suffix": "minutes",
                "layout": "horizontal" if layout == "HR" else "vertical",
                "show_total": layout == "VRTL",
            },
        }
        validate = item.create_response_model()
        for value in [0, 12.25, 90]:
            assert validate(answer=value).answer == value
        for value in [-1, 91]:
            if bounded:
                with pytest.raises(QuestionAnswerValidationError):
                    validate(answer=value)
            else:
                assert validate(answer=value).answer == value


def test_shuffle_nested_numeric_rows_keeps_placement_and_source_keys():
    data = numbers(randomized=True)
    shuffle(data)
    report = import_qsf(data)
    assert not report.diagnostics
    saved = Survey.from_dict(report.survey.to_dict())
    orders = {tuple(saved.draw_question_plan(order_seed=i)["order"]) for i in range(60)}
    assert orders == {
        ("other", "trips_7", "trips_2"), ("other", "trips_2", "trips_7"),
        ("trips_7", "trips_2", "other"), ("trips_2", "trips_7", "other"),
    }


def test_archived_form_owns_its_own_order_and_settings():
    data = numbers(randomized=True)
    data["SurveyElements"][-1]["Payload"]["Flow"].pop(0)
    report = import_qsf(data, include_archived_questions=True)
    assert report.survey.question_names == ["other"]
    bank = report.archived_questions
    validate_humanize_schema(bank.survey, bank.humanize_schema)
    assert bank.questions[0]["numeric_rows"] == {"7": "trips_7", "2": "trips_2"}
    assert len(bank.survey.question_order["blocks"]) == 1


@pytest.mark.parametrize("change", [
    {"DefaultChoices": {"7": {"Value": "5"}}}, {"Randomization": {"Type": "Advanced"}},
    {"ChoiceOrder": [2, 2]}, {"Configuration": {"CSSliderMin": "0"}},
    {"Choices": {"7": {"Display": "Bus", "DisplayLogic": {"Type": "If"}}, "2": {"Display": "Train"}}},
    {"QuestionText": "Time: ${e://Field/name}"},
])
def test_ambiguous_numeric_settings_stay_under_review(change):
    data = numbers(bounded=True)
    data["SurveyElements"][0]["Payload"].update(change)
    report = import_qsf(data)
    assert not report.numeric_row_settings
    assert any(d.feature == "CS" for d in report.diagnostics)


def test_split_and_inconsistent_forms_are_invalid():
    report = import_qsf(numbers())
    schema = deepcopy(report.humanize_schema)
    schema["questions"]["trips_2"]["format"]["show_total"] = False
    with pytest.raises(HumanizeSchemaValidationError, match="total setting"):
        validate_humanize_schema(report.survey, schema)
    survey = Survey(list(report.survey.questions))
    for i, name in enumerate(survey.question_names):
        survey.add_question_group(name, name, f"g{i}")
    with pytest.raises(HumanizeSchemaValidationError, match="adjacent"):
        validate_humanize_schema(survey, report.humanize_schema)


def test_cli_numeric_row_crosswalk(tmp_path):
    from tests.test_cli_qsf import invoke
    path = tmp_path / "rows.qsf"
    path.write_text(json.dumps(numbers(randomized=True)))
    result, env = invoke(path, tmp_path / "time.ep", "--strict")
    assert result.exit_code == 0, result.output
    assert env["data"]["numeric_rows"][0]["numeric_rows"] == {"7": "trips_7", "2": "trips_2"}
    assert env["data"]["numeric_row_guide"] in env["data"]["randomization_guides"]
