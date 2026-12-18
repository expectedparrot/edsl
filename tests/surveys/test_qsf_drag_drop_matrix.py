from copy import deepcopy

import pytest

from edsl import Survey
from edsl.coop.coop_humanize_schema import validate_humanize_schema
from edsl.coop.exceptions import HumanizeSchemaValidationError
from edsl.interop.qsf import import_qsf
from edsl.questions.exceptions import QuestionAnswerValidationError
from tests.surveys.test_qsf_matrix_statement_order import matrix_source


def drag_source():
    data, raw = matrix_source()
    raw.update(
        SubSelector="DND",
        Configuration={"NumColumns": "4", "Stack": "ON"},
        AnswerOrder=["2", "1"],
        RecodeValues={"2": "10"},
    )
    return data, raw


@pytest.mark.parametrize("force", ["ON", "RequestResponse", "OFF"])
def test_drag_drop_uses_matrix_answers_and_native_row_draws(force):
    data, raw = drag_source()
    raw["Validation"]["Settings"]["ForceResponse"] = force
    original = deepcopy(data)
    report = import_qsf(data)
    assert data == original
    survey = Survey.from_dict(report.survey.to_dict())
    validate_humanize_schema(survey, report.humanize_schema)
    settings = report.humanize_schema["questions"]["preference"]
    assert settings["format"] == {"type": "drag_drop", "columns": 4, "stack": True}
    assert bool(settings.get("request_response")) == (force == "RequestResponse")
    (matrix,) = survey.questions
    assert matrix.randomize_items
    assert matrix.question_items == ["Juice", "Tea", "Water"]
    assert matrix.question_options == ["High", "Low"]
    source = next(q for q in report.source.questions if q.id == raw["QuestionID"])
    assert [(c.id, c.recode) for c in source.scale] == [("2", "10"), ("1", None)]
    assert not any(c.recode for c in source.choices)
    answer = {"Tea": "High", "Juice": "Low", "Water": "High"}
    assert matrix._validate_answer({"answer": answer})["answer"] == answer
    partial = {"Tea": "Low"}
    if force == "ON":
        with pytest.raises(QuestionAnswerValidationError):
            matrix._validate_answer({"answer": partial})
    else:
        assert matrix._validate_answer({"answer": partial})["answer"] == partial


@pytest.mark.parametrize(
    "invalid",
    [
        {"columns": 0},
        {"columns": 5},
        {"columns": True},
        {"columns": "2"},
        {"stack": "OFF"},
    ],
)
def test_drag_format_validates_strict_settings(invalid):
    data, _ = drag_source()
    report = import_qsf(data)
    schema = report.humanize_schema
    schema["questions"]["preference"]["format"].update(invalid)
    with pytest.raises(HumanizeSchemaValidationError):
        validate_humanize_schema(report.survey, schema)


@pytest.mark.parametrize(
    "edit",
    [
        {"Configuration": {"Stack": "unknown"}},
        {"Configuration": {"NumColumns": 0}},
        {"DefaultChoices": {"2": "1"}},
        {"DynamicAnswers": {"Source": "QID2"}},
    ],
)
def test_unsupported_drag_behavior_needs_review(edit):
    data, raw = drag_source()
    raw.update(edit)
    report = import_qsf(data)
    assert not report.matrix_settings
    assert report.diagnostics
