from copy import deepcopy
import random

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from edsl.surveys.option_draw import draw_row_seeds, shuffle_pinned
from tests.surveys.test_qsf_import import rank_instrument


def matrix_source():
    data = rank_instrument()
    q = data["SurveyElements"][1]["Payload"]
    q.update(
        QuestionType="Matrix",
        Selector="Likert",
        SubSelector="SingleAnswer",
        Answers={"1": {"Display": "Low"}, "2": {"Display": "High"}},
        Validation={"Settings": {"ForceResponse": "OFF", "Type": "None"}},
    )
    return data, q


def test_realized_statement_order_preserves_answer_scale_on_reload():
    data, raw = matrix_source()
    original = deepcopy(data)
    report = import_qsf(data)
    (matrix,) = Survey.from_dict(report.survey.to_dict()).questions
    assert data == original
    assert not report.diagnostics
    assert matrix.randomize_items and matrix.question_options == ["Low", "High"]
    assert matrix.question_items == ["Juice", "Tea", "Water"]
    assert set(draw_row_seeds([matrix])) == {matrix.question_name}
    orders = {
        tuple(shuffle_pinned(matrix.question_items, [], random.Random(seed)))
        for seed in range(12)
    }
    assert len(orders) > 1 and all(
        set(row) == set(matrix.question_items) for row in orders
    )
    assert matrix._validate_answer({"answer": {"Tea": "Low"}})["answer"] == {
        "Tea": "Low"
    }


@pytest.mark.parametrize("edit", ["none", "advanced", "scale", "conditional"])
def test_explicit_fixed_and_unsupported_policy(edit):
    data, q = matrix_source()
    if edit == "none":
        q["Randomization"]["Type"] = "None"
    if edit == "advanced":
        q["Randomization"].update(Type="None", Advanced={"FixedOrder": ["8"]})
    if edit == "scale":
        q["AnswerRandomization"] = {"Type": "All"}
    if edit == "conditional":
        q["Choices"]["8"]["DisplayLogic"] = {"custom": "condition"}
    original = deepcopy(data)
    report = import_qsf(data)
    assert data == original
    assert not report.survey.questions[0].randomize_items
    assert any(d.feature == "Randomization" for d in report.diagnostics) == (
        edit != "none"
    )


def test_explicit_fixed_policy_preserves_rank_and_choice_ids():
    data = rank_instrument()
    raw = data["SurveyElements"][1]["Payload"]
    raw["Randomization"]["Type"] = "None"
    fixed = import_qsf(data)
    control = deepcopy(data)
    del control["SurveyElements"][1]["Payload"]["Randomization"]
    ordinary = import_qsf(control)
    assert fixed.survey.to_dict() == ordinary.survey.to_dict()
    assert fixed.rankings == ordinary.rankings
    assert fixed.survey.questions[0].question_options == ["Juice", "Tea", "Water"]
    assert not fixed.survey.questions_to_randomize
