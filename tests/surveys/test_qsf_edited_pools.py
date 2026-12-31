"""Edited static shuffle pools retain source identities after deletion and insertion."""

from copy import deepcopy

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from edsl.runner.question_resolution import resolve_question_data
from tests.surveys.test_qsf_choice_slots import MARKER, authored
from tests.surveys.test_qsf_matrix_statement_order import matrix_source


def edited_source():
    data = authored()
    q = data["SurveyElements"][0]["Payload"]
    q.update(
        Choices={str(i): {"Display": str(i)} for i in (1, 9, 10, 11)},
        ChoiceOrder=[1, 9, 10, 11], NextChoiceId=12,
    )
    q["Randomization"]["Advanced"] = {
        "FixedOrder": [MARKER] * 3 + ["4", "5"], "RandomizeAll": [1, "2", "3"]
    }
    return data, q


def test_one_surviving_option_does_not_shuffle_its_replacements():
    data, raw = edited_source()
    original = deepcopy(data)
    report = import_qsf(data)
    assert original == data
    assert not any(d.feature == "Randomization" for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    assert survey["answer"].question_options == ["1", "9", "10", "11"]
    assert "answer" not in (survey.questions_to_randomize or [])
    assert not survey.options_to_pin
    receipt, = [p for p in report.assignments if p.get("kind") == "appended_choices"]
    assert receipt["fixed_ids"] == ["9", "10", "11"]
    assert receipt["remaining_pool_ids"] == ["1"]
    assert receipt["retired_ids"] == ["2", "3", "4", "5"]


@pytest.mark.parametrize("case", ["counter", "future", "hidden", "split", "stale",
                                  "duplicate", "moved", "missing", "old", "empty"])
def test_ambiguous_edited_run_is_not_projected(case):
    data, raw = edited_source()
    layout = raw["Randomization"]["Advanced"]
    if case == "counter":
        del raw["NextChoiceId"]
    elif case == "future":
        raw["NextChoiceId"] = 11
    elif case == "hidden":
        layout["Undisplayed"] = ["4"]
    elif case == "split":
        layout["FixedOrder"] = [MARKER, "4", MARKER, MARKER, "5"]
    elif case == "stale":
        layout["FixedOrder"][-1] = "99"
    elif case == "duplicate":
        layout["RandomizeAll"][1] = "1"
    elif case == "moved":
        raw["ChoiceOrder"] = [9, 1, 10, 11]
    elif case == "missing":
        raw["ChoiceOrder"].pop()
    elif case == "old":
        layout["FixedOrder"][-1] = "10"
    else:
        layout["RandomizeAll"][0] = "6"
    assert any(d.feature == "Randomization" for d in import_qsf(data).diagnostics)


@pytest.mark.parametrize("kind", ["MC", "Matrix"])
@pytest.mark.parametrize("new_pin", [False, True])
def test_surviving_pool_shuffles_without_moving_the_tail(kind, new_pin):
    if kind == "MC":
        data, raw = edited_source()
    else:
        data, raw = matrix_source()
        raw["SubSelector"] = "MultipleAnswer"
    tail = "9" if new_pin else "4"
    raw.update(
        Choices={k: {"Display": v} for k, v in (("1", "A"), ("3", "B"), (tail, "C"))},
        ChoiceOrder=[3, 1, tail], NextChoiceId=10,
        Randomization={"Type": "Advanced", "Advanced": {
            "FixedOrder": [MARKER] * 3 + ["4", "5"], "RandomizeAll": [1, 2, 3]
        }},
    )
    report = import_qsf(data)
    assert not any(d.feature == "Randomization" for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    item = survey.questions[0]
    if kind == "MC":
        pins = survey.options_to_pin["answer"]
        assert pins == ["C"]
        orders = {tuple(item.draw(random_seed=i, pin_options=pins).question_options) for i in range(16)}
    else:
        assert item.items_to_pin == ["C"]
        orders = {
            tuple(resolve_question_data(item.to_dict(), {}, {}, item_randomization_seed=i)["question_items"])
            for i in range(16)
        }
        assert item.question_options == ["Low", "High"]
    assert orders == {("A", "B", "C"), ("B", "A", "C")}
