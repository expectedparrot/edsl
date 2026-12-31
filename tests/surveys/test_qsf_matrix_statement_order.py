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
        q["AnswerRandomization"] = {"Type": "Advanced", "Advanced": {"FixedOrder": ["1"]}}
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


def cell_branch_source():
    from tests.surveys.test_qsf_native_randomization import instrument
    from tests.surveys.test_qsf_stratified_allocation import branch

    data = instrument([["rating"], ["yes"], ["no"], ["finish"]])
    raw = data["SurveyElements"][0]["Payload"]
    raw.update(
        QuestionType="Matrix", Selector="Likert", SubSelector="SingleAnswer",
        ChoiceOrder=["8", "2"],
        Choices={"2": {"Display": "A"}, "8": {"Display": "Bob's {item}"}},
        AnswerOrder=["5", "3"],
        Answers={"3": {"Display": "Low"}, "5": {"Display": "High"}},
        Validation={"Settings": {"ForceResponse": "OFF", "Type": "None"}},
        Randomization={"Type": "All"},
    )
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    for i, operator in enumerate(("Selected", "NotSelected"), 1):
        flow[i] = branch("QIDrating", "8/3", [flow[i]], "FL_" + operator)
        flow[i]["BranchLogic"]["0"]["0"]["Operator"] = operator
    return data


def test_matrix_cell_branch_uses_source_ids_after_shuffle_and_reload(tmp_path):
    from tests.surveys.test_qsf_stratified_allocation import exposure_route

    result = import_qsf(cell_branch_source())
    assert not any(d.feature == "BranchLogic" for d in result.diagnostics)
    path = str(tmp_path / "cells.ep")
    result.survey.save(path)
    survey = Survey.load(path)
    assert survey["rating"].randomize_items
    for answers, middle in [
        ({"rating": {"A": "High", "Bob's {item}": "Low"}}, ["yes"]),
        ({"rating": {"Bob's {item}": "High", "A": "Low"}}, ["no"]),
        ({"rating": {"A": "Low"}}, []),
        ({"rating": None}, []),
        ({}, []),
    ]:
        assert exposure_route(survey, answers) == ["rating", *middle, "finish"]


@pytest.mark.parametrize("locator", ["8/1", "3/5", "8", "8/3/1"])
def test_unknown_matrix_cell_requires_review(locator):
    data = cell_branch_source()
    test = data["SurveyElements"][-1]["Payload"]["Flow"][1]["BranchLogic"]["0"]["0"]
    test["ChoiceLocator"] = "q://QIDrating/SelectableChoice/" + locator
    report = import_qsf(data)
    assert any(d.feature == "BranchLogic" for d in report.diagnostics)


@pytest.mark.parametrize("mode", ["All", "None"])
def test_even_presentation_with_all_statements_retains_the_authored_order_mode(mode):
    data, raw = matrix_source()
    raw["Randomization"] = {
        "Type": mode, "EvenPresentation": True, "Advanced": None, "TotalRandSubset": ""
    }
    report = import_qsf(data)
    assert not report.diagnostics
    matrix = Survey.from_dict(report.survey.to_dict()).questions[0]
    assert bool(matrix.randomize_items) == (mode == "All")
    assert matrix.question_options == ["Low", "High"]
    assert raw["Randomization"]["EvenPresentation"] is True


def cell_page_source():
    from tests.surveys.test_qsf_native_randomization import instrument

    data = instrument([["rating", "follow"], ["finish"]])
    elements = data["SurveyElements"]
    template = cell_branch_source()["SurveyElements"]
    elements[0] = template[0]
    logic = template[-1]["Payload"]["Flow"][1]["BranchLogic"]
    elements[1]["Payload"]["InPageDisplayLogic"] = dict(logic, inPage=True)
    return data


def test_same_page_matrix_cell_uses_row_label_in_both_runners():
    from edsl.surveys.in_page_conditions import group_navigation_survey, is_visible
    from tests.surveys.test_qsf_stratified_allocation import exposure_route

    report = import_qsf(cell_page_source())
    assert not any(d.feature == "DisplayLogic" for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    assert survey["rating"].randomize_items
    condition = report.in_page_conditions["follow"]
    assert condition.model_dump() == {
        "source": "rating", "row": "Bob's {item}", "option": "Low"
    }
    grouped = group_navigation_survey(survey, report.in_page_conditions)
    assert grouped.next_group()["question_names"] == ["rating", "follow"]
    for answer, expected in [
        ({"A": "High", "Bob's {item}": "Low"}, True),
        ({"Bob's {item}": "High", "A": "Low"}, False),
        ({"A": "Low"}, False),
        (None, False),
    ]:
        answers = {"rating": answer}
        assert is_visible(condition, answers) is expected
        assert ("follow" in exposure_route(survey, answers)) is expected


def test_invalid_same_page_matrix_cell_stays_in_review():
    data = cell_page_source()
    test = data["SurveyElements"][1]["Payload"]["InPageDisplayLogic"]["0"]["0"]
    test["ChoiceLocator"] = "q://QIDrating/SelectableChoice/99/3"
    report = import_qsf(data)
    assert not report.in_page_conditions
    assert any(d.feature == "DisplayLogic" for d in report.diagnostics)


@pytest.mark.parametrize("row", [None, "Missing"])
def test_matrix_condition_requires_a_real_row(row):
    from edsl.surveys.in_page_conditions import ChoiceGroup, validate_in_page_conditions

    survey = import_qsf(cell_page_source()).survey
    term = {"source": "rating", "option": "Low"}
    if row is not None:
        term["row"] = row
    test = ChoiceGroup(operator="any", terms=[term])
    with pytest.raises(ValueError, match="Unknown choice"):
        validate_in_page_conditions(survey, {"follow": test}, "group")


def test_consistency_flag_on_inactive_scale_does_not_disable_statement_shuffle():
    data, raw = matrix_source()
    raw["Randomization"] = {"Type": "All", "ConsistentScaleReversal": True}
    raw["AnswerRandomization"] = {"Type": "None", "ConsistentScaleReversal": True}
    report = import_qsf(data)
    assert not report.diagnostics
    matrix = Survey.from_dict(report.survey.to_dict()).questions[0]
    assert matrix.randomize_items and matrix.question_options == ["Low", "High"]
    raw["AnswerRandomization"]["Type"] = "ScaleReversal"
    survey = import_qsf(data).as_survey(strict=True)
    assert survey.scale_direction_randomization["questions"] == [matrix.question_name]
    assert survey.questions[0].randomize_items


@pytest.mark.parametrize("row_draw", [True, False])
def test_draw_answer_columns_independently_of_statement_slots(row_draw, monkeypatch):
    from edsl.surveys.option_draw import draw_option_permutations, replay_option_draw

    data, raw = pinned_matrix_source()
    if not row_draw:
        del raw["Randomization"]
    raw["AnswerRandomization"] = {"Type": "All", "Advanced": None, "TotalRandSubset": ""}
    survey = Survey.from_dict(import_qsf(data).as_survey(strict=True).to_dict())
    matrix, = survey.questions
    assert matrix.randomize_items is row_draw
    assert (matrix.items_to_pin or []) == (["Water"] if row_draw else [])
    assert survey.questions_to_randomize == [matrix.question_name]
    assert survey.scale_direction_randomization is None
    draws = set()
    rng = random.Random(42)
    monkeypatch.setattr(random, "getrandbits", rng.getrandbits)
    for _ in range(10):
        token, order = draw_option_permutations(survey.questions, survey.questions_to_randomize)[matrix.question_name]
        assert order == replay_option_draw(matrix.question_name, ["Low", "High"], {"seed": token, "pin_options": []})
        draws.add(tuple(order))
    assert draws == {("High", "Low"), ("Low", "High")}


def test_coupled_column_reversal_does_not_become_independent_draws():
    data, raw = matrix_source()
    raw["AnswerRandomization"] = {"Type": "ScaleReversal", "ConsistentScaleReversal": True}
    other = dict(raw, QuestionID="QID_copy", DataExportTag="other")
    data["SurveyElements"].append(dict(Element="SQ", PrimaryAttribute="QID_copy", Payload=other))
    data["SurveyElements"][2]["Payload"][0]["BlockElements"].append(
        {"Type": "Question", "QuestionID": "QID_copy"}
    )
    result = import_qsf(data)
    assert not any(d.feature == "AnswerRandomization" for d in result.diagnostics)
    survey = Survey.from_dict(result.survey.to_dict())
    assert survey.scale_direction_randomization["method"] == "shared_forward_reverse"
    assert survey.scale_direction_randomization["questions"] == ["preference", "other"]


def test_new_matrix_rows_follow_live_pool_in_authored_order():
    data, raw = pinned_matrix_source()
    raw["Choices"].update({"22": {"Display": "Milk"}, "21": {"Display": "Soda"}})
    raw["ChoiceOrder"] = [2, 19, 8, 22, 21]
    raw["NextChoiceId"] = 23
    raw["Randomization"]["Advanced"].update(
        FixedOrder=["{~Randomized~}"] * 5, RandomizeAll=[2, 3, 8, 12, 19],
    )
    report = import_qsf(data)
    assert not any(d.feature == "Randomization" for d in report.diagnostics)
    (matrix,) = Survey.from_dict(report.survey.to_dict()).questions
    assert matrix.randomize_items
    assert matrix.items_to_pin == ["Milk", "Soda"]
    assert matrix.question_items[-2:] == matrix.items_to_pin
    assert matrix.question_options == ["Low", "High"]
    assert report.assignments[-1]["fixed_ids"] == ["22", "21"]


@pytest.mark.parametrize("split", [False, True])
def test_unused_matrix_slots_collapse_only_within_a_single_run(split):
    data, raw = pinned_matrix_source()
    slots = ["{~Randomized~}"] * 4
    slots.insert(2 if split else 4, "8")
    raw["Randomization"]["Advanced"]["FixedOrder"] = slots
    report = import_qsf(data)
    assert any(d.feature == "Randomization" for d in report.diagnostics) == split
    if not split:
        (matrix,) = Survey.from_dict(report.survey.to_dict()).questions
        assert matrix.randomize_items and matrix.items_to_pin == ["Water"]
        assert matrix.question_items[-1] == "Water"


def test_cli_reports_pinned_matrix_rows_after_reload(tmp_path):
    import json
    from click.testing import CliRunner
    from edsl.__main__ import app

    source, raw = pinned_matrix_source()
    path = tmp_path / "matrix.ep"
    survey = import_qsf(source).survey
    survey.git.save(str(path), sync_coop=False)
    result = CliRunner().invoke(app, ["surveys", "show", str(path)])
    assert result.exit_code == 0, result.output
    (question,) = json.loads(result.output)["data"]["questions"]
    assert question["randomize_items"]
    assert question["items_to_pin"] == ["Water"]


@pytest.mark.parametrize("pinned", [False, True])
def test_checkbox_grid_row_draw_preserves_column_values_and_answers(tmp_path, pinned):
    from edsl.runner.question_resolution import resolve_question_data

    data, raw = matrix_source()
    raw["SubSelector"] = "MultipleAnswer"
    if pinned:
        raw["Randomization"] = {
            "Type": "Advanced",
            "Advanced": {
                "FixedOrder": ["{~Randomized~}", "19", "{~Randomized~}"],
                "RandomizeAll": ["8", "2"],
            },
        }
    report = import_qsf(data)
    assert not any(d.feature == "Randomization" for d in report.diagnostics)
    path = str(tmp_path / "checkbox.ep")
    report.survey.save(path, sync_coop=False)
    matrix, = Survey.git.load(path, sync_coop=False).questions
    assert matrix.question_type == "checkbox_matrix"
    assert matrix.randomize_items and matrix.items_to_pin == (["Tea"] if pinned else [])
    assert set(draw_row_seeds([matrix])) == {matrix.question_name}
    seen = set()
    for seed in range(24):
        served = resolve_question_data(matrix.to_dict(), {}, {}, item_randomization_seed=seed)
        assert served["question_options"] == ["Low", "High"]
        if pinned:
            assert served["question_items"][1] == "Tea"
        seen.add(tuple(served["question_items"]))
    assert len(seen) == (2 if pinned else 6)
    response = {"Juice": ["High", "Low"], "Water": [], "Tea": ["Low"]}
    assert matrix._validate_answer({"answer": response})["answer"] == response


def test_checkbox_grid_with_conditional_rows_still_requires_review():
    data, raw = matrix_source()
    raw["SubSelector"] = "MultipleAnswer"
    raw["Choices"]["19"]["DisplayLogic"] = {"Type": "BooleanExpression"}
    report = import_qsf(data)
    assert any(d.feature == "Randomization" for d in report.diagnostics)
    assert not report.survey[0].randomize_items


def column_source(multiple, count):
    data = cell_branch_source()
    elements = data["SurveyElements"]
    if multiple:
        elements[0]["Payload"]["SubSelector"] = "MultipleAnswer"
    for i, step in enumerate(elements[-1]["Payload"]["Flow"][1:3]):
        test = step["BranchLogic"]["0"]["0"]
        mode = "SelectedAnswerCount" if count else "SelectableAnswer"
        test["ChoiceLocator"] = test["LeftOperand"] = f"q://QIDrating/{mode}/3"
        if count:
            test.update(Operator=("GreaterThanOrEqual", "LessThan")[i], RightOperand="2")
    return data


@pytest.mark.parametrize("multiple", [True, False])
@pytest.mark.parametrize("count", [True, False])
def test_column_counts_and_presence_follow_source_ids_after_reload(multiple, count):
    from tests.surveys.test_qsf_stratified_allocation import exposure_route

    report = import_qsf(column_source(multiple, count))
    assert not any(d.feature == "BranchLogic" for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    for answer, expected in [
        (None, []),
        ({}, ["no"]),
        ({"A": "High"}, ["no"]),
        ({"A": "Low"}, ["no" if count else "yes"]),
        ({"Bob's {item}": "Low", "A": "Low"}, ["yes"]),
    ]:
        if multiple and answer:
            answer = {k: ["High", "Low"] if v == "Low" else ["High"] for k, v in answer.items()}
        assert exposure_route(survey, {"rating": answer}) == ["rating", *expected, "finish"]


@pytest.mark.parametrize("case", ["answer", "count", "hidden", "operator", "source", "loop", "dynamic"])
def test_ambiguous_matrix_counts_stay_under_review(case):
    data = column_source(False, True)
    elements = data["SurveyElements"]
    test = elements[-1]["Payload"]["Flow"][1]["BranchLogic"]["0"]["0"]
    if case == "answer":
        test["ChoiceLocator"] = test["LeftOperand"] = "q://QIDrating/SelectedAnswerCount/99"
    elif case == "count":
        test["RightOperand"] = "1 + 1"
    elif case == "hidden":
        test["_HiddenExpression"] = True
    elif case == "operator":
        test["Operator"] = "Selected"
    elif case == "source":
        test["QuestionIDFromLocator"] = "QIDother"
    elif case == "loop":
        test["QuestionIsInLoop"] = "yes"
    else:
        elements[0]["Payload"]["DynamicAnswersData"] = {"Source": "QIDearlier"}
    report = import_qsf(data)
    assert any(d.feature == "BranchLogic" for d in report.diagnostics)


def test_submitted_column_counts_create_a_submit_boundary():
    from tests.surveys.test_qsf_stratified_allocation import exposure_route

    data = cell_page_source()
    follow = data["SurveyElements"][1]["Payload"]
    logic = follow.pop("InPageDisplayLogic")
    logic["inPage"] = False
    logic["0"]["0"].update(
        ChoiceLocator="q://QIDrating/SelectedAnswerCount/3", Operator="EqualTo", RightOperand="1",
    )
    follow["DisplayLogic"] = logic
    report = import_qsf(data)
    assert not any(d.feature == "DisplayLogic" for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    assert survey.next_group()["question_names"] == ["rating"]
    for rating, show in [(None, False), ({"A": "Low"}, True), ({"A": "High"}, False)]:
        assert ("follow" in exposure_route(survey, {"rating": rating})) == show


@pytest.mark.parametrize("option, op, n", [
    ("absent", "==", 1), ("Low", "or", 1), ("Low", "<", True), ("Low", ">", -1),
])
def test_column_rule_rejects_invalid_parameters(option, op, n):
    from edsl.surveys.rules import matrix_column_condition

    grid = import_qsf(cell_branch_source()).survey["rating"]
    with pytest.raises(ValueError):
        matrix_column_condition(grid, option, op, n)


@pytest.mark.parametrize("edit", ["valid", "swap", "unissued", "reordered", "missing_counter", "one_survivor"])
def test_edited_identity_grid_requires_consistent_live_rows(edit):
    data, raw = pinned_matrix_source()
    raw["Choices"] = {k: {"Display": f"Row {k}"} for k in ["1", "3", "4", "9", "10"]}
    raw["ChoiceOrder"] = [1, 9, 3, 10, 4]
    raw["NextChoiceId"] = 11
    layout = raw["Randomization"]["Advanced"]
    layout.update(FixedOrder=[1, 2, 3, 4, 5], RandomizeAll=[])
    if edit == "swap":
        raw["ChoiceOrder"] = [3, 9, 1, 10, 4]
    if edit == "unissued":
        raw["NextChoiceId"] = 10
    if edit == "reordered":
        layout["FixedOrder"] = [1, 3, 2, 4, 5]
    if edit == "missing_counter":
        del raw["NextChoiceId"]
    if edit == "one_survivor":
        layout["FixedOrder"] = [1, 2]
    report = import_qsf(data)
    assert any(d.feature == "Randomization" for d in report.diagnostics) == (edit != "valid")
    if edit == "valid":
        (grid,) = Survey.from_dict(report.survey.to_dict()).questions
        assert not grid.randomize_items
        assert grid.question_items == ["Row 1", "Row 9", "Row 3", "Row 10", "Row 4"]
        assert report.assignments[-1]["fixed_ids"] == ["9", "10"]


@pytest.mark.parametrize("broken", [None, "duplicate", "unbound", "overlap", "sample"])
def test_reversal_and_shuffle_use_separate_authored_slots(broken):
    from edsl.surveys.option_draw import replay_row_draw
    data, raw = pinned_matrix_source()
    raw["Choices"].update({"27": {"Display": "Milk"}, "31": {"Display": "Soda"}})
    raw["ChoiceOrder"] += [27, 31]
    layout = raw["Randomization"]["Advanced"]
    raw["Randomization"]["ConsistentScaleReversal"] = True
    layout.update(
        FixedOrder=["{~ScaleReversal~}", "{~Randomized~}", 8, "{~ScaleReversal~}", "{~Randomized~}"],
        ScaleReversal=["31", 27],
    )
    if broken == "duplicate":
        layout["ScaleReversal"][1] = "31"
    if broken == "overlap":
        layout["RandomizeAll"][0] = "31"
    if broken == "sample":
        layout["RandomSubSet"] = ["2"]
    if broken == "unbound":
        layout["FixedOrder"].pop()
    result = import_qsf(data)
    if broken:
        assert any(d.feature == "Randomization" for d in result.diagnostics)
        return
    grid, = Survey.from_dict(result.as_survey(strict=True).to_dict()).questions
    assert grid.consistent_item_reversal
    assert grid.items_to_pin == ["Water"]
    assert grid.items_to_reverse == ["Soda", "Milk"]
    assert grid.question_items == ["Soda", "Tea", "Water", "Milk", "Juice"]
    draws = set()
    for seed in range(24):
        rows = replay_row_draw(grid.question_items, grid.items_to_pin, seed, grid.items_to_reverse)
        assert rows[2] == "Water" and set(rows[1::3]) == {"Juice", "Tea"}
        assert rows[0::3] == (["Milk", "Soda"] if seed % 2 else ["Soda", "Milk"])
        draws.add(tuple(rows))
    assert len(draws) == 4


@pytest.mark.parametrize("policy", ["Advanced", "ScaleReversal"])
def test_passive_message_order_requires_an_empty_inventory(policy):
    from edsl.interop.qsf.choices import inactive_choice_order
    passage = {"QuestionType": "DB", "Selector": "TB", "Randomization": policy}
    assert inactive_choice_order(passage)
    assert not inactive_choice_order(dict(passage, Choices={"1": {"Display": "Active"}}))
    assert not inactive_choice_order(dict(passage, DynamicChoices={"QID": "QID2"}))
    assert not inactive_choice_order(dict(passage, QuestionType="MC", Selector="SAVR"))


def test_checkbox_matrix_branch_matches_membership_in_the_specified_row():
    from tests.surveys.test_qsf_stratified_allocation import exposure_route

    data = cell_branch_source()
    data["SurveyElements"][0]["Payload"]["SubSelector"] = "MultipleAnswer"
    report = import_qsf(data)
    assert not any(d.feature == "BranchLogic" for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    for answer, path in [
        ({"Bob's {item}": ["High", "Low"]}, ["yes"]),
        ({"Bob's {item}": ["High"], "A": ["Low"]}, ["no"]),
        ({"A": ["Low"]}, []), (None, []),
    ]:
        assert exposure_route(survey, {"rating": answer}) == ["rating", *path, "finish"]


@pytest.mark.parametrize("carry", [False, True])
def test_column_counts_exclude_stale_rows_after_edit(carry):
    from tests.surveys.test_qsf_conditional_rows import form
    from tests.surveys.test_qsf_entered_form_rows import roster
    from tests.surveys.test_qsf_stratified_allocation import branch
    from tests.surveys.test_qsf_native_randomization import instrument

    data = roster() if carry else form()
    extra = instrument([["high"]])["SurveyElements"]
    data["SurveyElements"].insert(2, extra[0])
    bank, root = [e["Payload"] for e in data["SurveyElements"][-2:]]
    block = extra[1]["Payload"][0]
    block["ID"] = "BL_high"
    bank.append(block)
    gate = branch("QIDrate", "1", [{"Type": "Block", "ID": "BL_high", "FlowID": "FL_high"}], "FL_gate")
    loc = "q://QIDrate/SelectedAnswerCount/2"
    gate["BranchLogic"]["0"]["0"].update(ChoiceLocator=loc, LeftOperand=loc, Operator="EqualTo", RightOperand="1")
    root["Flow"].append(gate)
    report = import_qsf(data)
    assert not any(d.feature == "BranchLogic" for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    rule, = [r for r in survey.rule_collection.non_default_rules if r.current_q == survey.question_names.index("high")]
    first, second = survey.question_names[:2]
    key = "row_3" if carry else "row_8"
    for text, skip in [("A", False), ("", True), (None, True)]:
        answers = {first: text, second: "B", "rate": {key: "High"}}
        assert bool(rule.evaluate({k + ".answer": v for k, v in answers.items()})) == skip
