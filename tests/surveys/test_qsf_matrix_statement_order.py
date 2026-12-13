from copy import deepcopy
import random

import pytest

from edsl import Survey
from edsl.questions.exceptions import QuestionAnswerValidationError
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


def pinned_matrix_source():
    data, raw = matrix_source()
    raw["Randomization"] = {
        "Type": "Advanced",
        "ConsistentScaleReversal": False,
        "EvenPresentation": False,
        "Advanced": {
            "FixedOrder": ["{~Randomized~}", 8, "{~Randomized~}"],
            "RandomizeAll": [19, "2"],
            "RandomSubSet": [],
            "Undisplayed": [],
            "ScaleReversal": [],
            "TotalRandSubset": 0,
        },
    }
    return data, raw


def test_advanced_slots_pin_the_source_statement_and_keep_scale_after_reload(tmp_path):
    data, raw = pinned_matrix_source()
    original = deepcopy(data)
    raw["AnswerRandomization"] = {"TotalRandSubset": ""}
    report = import_qsf(data)
    assert not report.diagnostics
    assert (
        raw["Randomization"]
        == original["SurveyElements"][1]["Payload"]["Randomization"]
    )
    path = tmp_path / "matrix.ep"
    report.survey.save(str(path))
    (matrix,) = Survey.load(str(path)).questions
    assert matrix.randomize_items and matrix.items_to_pin == ["Water"]
    assert matrix.question_options == ["Low", "High"]
    orders = {
        tuple(
            shuffle_pinned(
                matrix.question_items, matrix.items_to_pin, random.Random(seed)
            )
        )
        for seed in range(16)
    }
    assert orders == {("Tea", "Water", "Juice"), ("Juice", "Water", "Tea")}
    assert matrix._validate_answer({"answer": {"Water": "High"}})["answer"] == {
        "Water": "High"
    }


@pytest.mark.parametrize(
    "field,value",
    [
        ("RandomizeAll", ["2", "2"]),
        ("RandomizeAll", ["2", "99"]),
        ("RandomSubSet", ["2"]),
        ("ScaleReversal", ["2"]),
        ("Undisplayed", ["8"]),
        ("FixedOrder", ["{~Randomized~}", "8"]),
        ("Unknown", True),
    ],
)
def test_ambiguous_advanced_matrix_draw_remains_reviewable(field, value):
    data, raw = pinned_matrix_source()
    raw["Randomization"]["Advanced"][field] = value
    report = import_qsf(data)
    assert any(d.feature == "Randomization" for d in report.diagnostics)
    assert not report.survey.questions[0].randomize_items


def test_authored_hidden_rows_are_absent_from_display_and_answers():
    data, raw = pinned_matrix_source()
    raw["AnswerRandomization"] = {
        "Type": "None",
        "EvenPresentation": False,
        "ConsistentScaleReversal": False,
    }
    policy = raw["Randomization"]["Advanced"]
    policy.update(FixedOrder=["{~Randomized~}"] * 2, Undisplayed=["8"])
    report = import_qsf(data)
    (matrix,) = report.as_survey(strict=True).questions
    assert matrix.question_items == ["Tea", "Juice"] and matrix.randomize_items
    assert matrix.question_options == ["Low", "High"]
    assert "8" in raw["Choices"]
    with pytest.raises(QuestionAnswerValidationError):
        matrix._validate_answer({"answer": {"Water": "High"}})


@pytest.mark.parametrize("required", [False, True])
def test_bipolar_pairs_keep_polarity_scale_and_answer_identity(required):
    data, raw = pinned_matrix_source()
    raw["Selector"] = "Bipolar"
    del raw["SubSelector"]
    raw["Validation"]["Settings"]["ForceResponse"] = "ON" if required else "OFF"
    for row, pair in zip(raw["Choices"].values(), ["Cold:Hot", "Bad:Good", "Weak:Strong"]):
        row["Display"] = pair
    report = import_qsf(data)
    assert not any(d.feature == "Randomization" for d in report.diagnostics)
    (matrix,) = Survey.from_dict(report.survey.to_dict()).questions
    assert matrix.allow_partial is (not required)
    assert matrix.randomize_items
    pinned = raw["Choices"]["8"]["Display"]
    orders = {
        tuple(shuffle_pinned(matrix.question_items, matrix.items_to_pin, random.Random(seed)))
        for seed in range(16)
    }
    assert len(orders) == 2 and all(order[1] == pinned for order in orders)
    assert set(matrix.question_items) == {"Cold:Hot", "Bad:Good", "Weak:Strong"}
    assert matrix.question_options == ["Low", "High"]
    partial = {"answer": {pinned: "High"}}
    if required:
        with pytest.raises(QuestionAnswerValidationError):
            matrix._validate_answer(partial)
    else:
        assert matrix._validate_answer(partial)["answer"] == partial["answer"]


def test_bipolar_scale_reversal_still_requires_review():
    data, raw = pinned_matrix_source()
    raw.update(Selector="Bipolar", SubSelector=None)
    raw["Randomization"]["Advanced"]["ScaleReversal"] = ["2"]
    report = import_qsf(data)
    assert any(d.feature == "Randomization" for d in report.diagnostics)
    assert not report.survey.questions[0].randomize_items
