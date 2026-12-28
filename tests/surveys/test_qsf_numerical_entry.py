"""Compare a native time diary with the same design imported from a QSF."""

import json
from pathlib import Path

import pytest

from edsl import Model, QuestionMultipleChoice, QuestionNumerical, Survey
from edsl.interop.qsf import import_qsf
from edsl.questions.exceptions import QuestionAnswerValidationError


DIARY = Path(__file__).parent / "fixtures" / "time_diary.qsf"


def time_diary():
    diary = QuestionMultipleChoice(
        question_name="diary",
        question_text="Did you keep a time diary yesterday?",
        question_options=["Yes", "No"],
    )
    hours = QuestionNumerical(
        question_name="hours",
        question_text="How many hours did you spend reading yesterday?",
        min_value=0,
        max_value=24,
    )
    return Survey([diary, hours]).add_stop_rule("diary", "{{ diary.answer }} == 'No'")


def test_time_diary_after_import_and_reload(tmp_path):
    native = time_diary()
    imported = Survey.from_qsf(DIARY, strict=True)
    path = tmp_path / "diary.ep"
    imported.git.save(path, sync_coop=False)
    reopened = Survey.git.load(path, sync_coop=False)

    for survey in (native, reopened):
        assert survey.question_names == ["diary", "hours"]
        assert survey["diary"].question_options == ["Yes", "No"]
        # A zero-hour entry and a skipped question must remain distinct in Results.
        for reply, expected_hours in [("No", None), ("Yes", 0)]:
            model = Model(
                "test", canned_response={"diary": json.dumps(reply), "hours": "0"}
            )
            result = survey.by(model).run(
                cache=False,
                disable_remote_cache=True,
                disable_remote_inference=True,
                progress_bar=False,
                stop_on_exception=True,
            )[0]
            assert result.answer == {"diary": reply, "hours": expected_hours}

        hours = survey["hours"]
        assert hours.question_text == native["hours"].question_text
        assert hours.question_type == "numerical"
        for value in (0, 1.5, 24):
            assert hours._validate_answer({"answer": value})["answer"] == value
        for value in (-0.1, 24.1, "unknown"):
            with pytest.raises(QuestionAnswerValidationError):
                hours._validate_answer({"answer": value})


@pytest.mark.parametrize(
    "limits, expected",
    [
        ({"Min": "-2.5", "Max": ""}, (-2.5, None)),
        ({"Max": 0}, (None, 0)),
    ],
)
def test_one_sided_bounds(limits, expected):
    source = json.loads(DIARY.read_text())
    settings = source["SurveyElements"][1]["Payload"]["Validation"]["Settings"]
    settings["ValidNumber"] = limits
    hours = Survey.from_qsf(source, strict=True)["hours"]
    assert (hours.min_value, hours.max_value) == expected


@pytest.mark.parametrize(
    "settings",
    [
        {"ForceResponse": "OFF"},
        {"ForceResponseType": "RequestResponse"},
        {"ValidNumber": {"Min": "0", "Max": "24", "NumDecimals": "0"}},
        {"ValidNumber": {"Min": "9", "Max": "2"}},
        {"ValidNumber": {"Min": "0.0000000000000000001234567890123456789"}},
        {"ValidNumber": {"Max": "NaN"}},
        {"ValidNumber": {"Min": True}},
        {"ValidNumber": {"Max": "${e://Field/limit}"}},
        {"ValidNumber": "unexpected"},
        {"ValidNumber": {"Min": "", "Max": ""}},
        {"CustomValidation": {"Logic": {}}},
        {"Type": "CustomValidation"},
    ],
)
def test_untranslated_validation_still_requires_review(settings):
    source = json.loads(DIARY.read_text())
    source["SurveyElements"][1]["Payload"]["Validation"]["Settings"].update(settings)
    report = import_qsf(source)
    assert report.survey["hours"].question_type == "free_text"
    assert any(
        d.source_id == "QID2" and d.feature in {"Validation", "RequestResponse"}
        for d in report.diagnostics
    )
    with pytest.raises(ValueError, match="QID2"):
        report.as_survey(strict=True)


def test_numeric_wording_alone_does_not_change_free_text():
    source = json.loads(DIARY.read_text())
    del source["SurveyElements"][1]["Payload"]["Validation"]
    question = Survey.from_qsf(source, strict=True)["hours"]
    assert question.question_type == "free_text"
    assert (
        question._validate_answer({"answer": "all afternoon"})["answer"]
        == "all afternoon"
    )
