"""Submitted choices filter matrix rows before the grid is shuffled."""

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from edsl.runner.question_resolution import resolve_question_data
from tests.surveys.test_qsf_native_randomization import instrument, randomizer
from tests.surveys.test_qsf_stratified_allocation import branch


def make_grid(operator="Selected"):
    data = instrument([["used"], ["rate"]])
    first, grid, _, flow = data["SurveyElements"]
    first["Payload"].update(
        QuestionType="MC", Selector="MAVR",
        Choices={"2": {"Display": "Bus"}, "4": {"Display": "Rail"}},
        ChoiceOrder=["2", "4"],
    )
    choices = {}
    for key, choice in [("8", "2"), ("3", "4")]:
        logic = branch("QIDused", choice, [], "FL_test")["BranchLogic"]
        logic["0"]["0"]["Operator"] = operator
        choices[key] = {"Display": "Repeat", "DisplayLogic": logic}
    grid["Payload"].update(
        QuestionType="Matrix", Selector="Likert", SubSelector="SingleAnswer",
        Choices=choices, ChoiceOrder=list(choices),
        Answers={"1": {"Display": "Low"}, "2": {"Display": "High"}},
        Randomization={"Type": "All"},
        Validation={"Settings": {"ForceResponse": "OFF", "Type": "None"}},
    )
    return data, grid["Payload"], flow["Payload"]["Flow"]


@pytest.mark.parametrize("operator", ["Selected", "NotSelected"])
def test_shuffle_only_eligible_keys_after_reopening(operator):
    data, _, _ = make_grid(operator)
    report = import_qsf(data)
    assert not report.diagnostics
    saved = Survey.from_dict(report.survey.to_dict())
    grid = saved["rate"]
    assert grid.randomize_items
    for picked in ([], ["Bus"], ["Rail"], ["Bus", "Rail"]):
        expected = {
            key for key, name in [("row_8", "Bus"), ("row_3", "Rail")]
            if (name in picked) == (operator == "Selected")
        }
        rule, = saved.rule_collection.applicable_rules(1, before_rule=True)
        assert rule.evaluate({"used.answer": picked}) == (not expected)
        if not expected:
            continue
        orders = set()
        for seed in range(12):
            shown = resolve_question_data(grid.to_dict(), {"used": picked}, {}, item_randomization_seed=seed)
            assert shown["item_labels"] == dict.fromkeys(expected, "Repeat")
            assert set(shown["question_items"]) == expected
            orders.add(tuple(shown["question_items"]))
        assert len(orders) == len(expected)


def test_fixed_row_keeps_grid_when_nothing_was_picked():
    data, grid, _ = make_grid()
    del grid["Choices"]["8"]["DisplayLogic"]
    saved = import_qsf(data).survey
    assert not saved.rule_collection.applicable_rules(1, before_rule=True)
    assert saved["rate"].render({"used": {"answer": []}}).question_items == ["row_8"]


@pytest.mark.parametrize("case", ["future", "stale", "hidden", "operand", "same_page", "shuffled"])
def test_unsupported_sources_leave_review(case):
    data, grid, flow = make_grid("NotSelected")
    test = grid["Choices"]["8"]["DisplayLogic"]["0"]["0"]
    if case == "future":
        flow.reverse()
    if case == "stale":
        test["QuestionIDFromLocator"] = "QIDold"
    if case == "hidden":
        test["_HiddenExpression"] = True
    if case == "operand":
        test["RightOperand"] = "other"
    if case == "same_page":
        a, b = data["SurveyElements"][-2]["Payload"]
        a["BlockElements"].extend(b["BlockElements"])
        flow.pop()
    if case == "shuffled":
        flow[:] = [randomizer(flow[:])]
    report = import_qsf(data)
    assert any(d.feature == "DisplayLogic" for d in report.diagnostics)


@pytest.mark.parametrize("supported", [True, False])
def test_challenge_stays_in_balanced_subset_only_when_mapped(supported):
    data = instrument([["a"], ["b", "verify"], ["c"]])
    data["SurveyElements"][2]["Payload"].update(
        QuestionType="Captcha", Selector="V2" if supported else "Unknown",
    )
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    flow[:] = [randomizer(flow[:], SubSet=2, EvenPresentation=True)]
    report = import_qsf(data, allocation_scope="test")
    assert any(d.category == "human_verification" for d in report.diagnostics)
    if not supported:
        assert any(d.feature == "Randomizer" for d in report.diagnostics)
        assert "verify" not in report.survey.question_names
        return
    assert report.humanize_schema["questions"]["verify"]["human_verification"] == "turnstile"
    assert not any(d.feature == "Randomizer" for d in report.diagnostics)
    draw, = [a for a in report.assignments if a["kind"] == "balanced_block_subset"]
    assert draw["alternatives"][1]["questions"] == ["b", "verify"]


def test_skipping_a_branch_does_not_reveal_unselected_rows():
    data, _, flow = make_grid("NotSelected")
    shell = instrument([["consent"]])
    intro, blocks, root = shell["SurveyElements"]
    intro["Payload"].update(
        QuestionType="MC", Selector="SAVR", Choices={"1": {"Display": "Yes"}, "2": {"Display": "No"}},
        ChoiceOrder=["1", "2"],
    )
    blocks["Payload"][0]["ID"] = "BL_gate"
    gate = root["Payload"]["Flow"][0]
    gate.update(ID="BL_gate", FlowID="FL_gate")
    data["SurveyElements"].insert(0, intro)
    data["SurveyElements"][-2]["Payload"].extend(blocks["Payload"])
    flow[:] = [gate, branch("QIDconsent", "1", flow[:], "FL_arm")]
    report = import_qsf(data)
    assert not report.diagnostics
    survey = Survey.from_dict(report.survey.to_dict())
    assert isinstance(survey["rate"].question_items, str)
    rules = survey.rule_collection.applicable_rules(2, before_rule=True)
    for state, expected in [
        ({"consent.answer": "No"}, True),
        ({"consent.answer": "No", "used.answer": ["Rail"]}, True),
        ({"consent.answer": "Yes", "used.answer": []}, False),
        ({"consent.answer": "Yes", "used.answer": ["Rail", "Bus"]}, True),
    ]:
        assert any(r.evaluate(state) for r in rules) == expected

def grid_pair(*, same_block=False):
    data, grid, flow = make_grid()
    parent = data["SurveyElements"][0]["Payload"]
    parent.update(
        QuestionType="Matrix", Selector="Likert", SubSelector="SingleAnswer",
        Answers={"1": {"Display": "No"}, "2": {"Display": "Yes"}},
        AnswerOrder=["1", "2"], Randomization={"Type": "All"},
    )
    for choice in grid["Choices"].values():
        test = choice["DisplayLogic"]["0"]["0"]
        test["ChoiceLocator"] += "/1"
    if same_block:
        first, second = data["SurveyElements"][-2]["Payload"]
        first["BlockElements"] += [{"Type": "Page Break"}, *second["BlockElements"]]
        flow.pop()
    return data, parent, grid


@pytest.mark.parametrize("same_block", [True, False])
@pytest.mark.parametrize("mode", ["Selected", "NotSelected", "EqualTo", "GreaterThan", "checkbox"])
def test_submitted_grid_filters_followup_before_shuffle(same_block, mode):
    data, parent, grid = grid_pair(same_block=same_block)
    if mode == "checkbox":
        parent["SubSelector"] = "MultipleAnswer"
    else:
        for row in grid["Choices"].values():
            test = row["DisplayLogic"]["0"]["0"]
            test["Operator"] = mode
            if mode in ("EqualTo", "GreaterThan"):
                test["ChoiceLocator"] = test["ChoiceLocator"][:-2].replace("SelectableChoice", "SelectedAnswerRecode")
                test["RightOperand"] = "1"
                if mode == "GreaterThan":
                    parent["RecodeValues"] = {"1": "2.5", "2": "-1"}
    report = import_qsf(data)
    assert not any(d.feature == "DisplayLogic" for d in report.diagnostics)
    saved = Survey.from_dict(report.survey.to_dict())
    grid = saved["rate"]
    assert grid.randomize_items
    rule, = saved.rule_collection.applicable_rules(1, before_rule=True)
    match, miss = ("Yes", "No") if mode == "NotSelected" else ("No", "Yes")
    if mode == "checkbox":
        match, miss = [match], [miss]
    for answer, keys in [
        ({}, set()), ({"Bus": None}, set()), ({"Rail": miss}, set()),
        ({"Bus": match}, {"row_8"}), ({"Rail": match}, {"row_3"}),
        ({"Bus": match, "Rail": match}, {"row_8", "row_3"}),
    ]:
        assert rule.evaluate({"used.answer": answer}) == (not keys)
        if keys:
            actual = resolve_question_data(grid.to_dict(), {"used": answer}, {}, item_randomization_seed=3)
            assert set(actual["question_items"]) == keys


@pytest.mark.parametrize("issue", ["same_page", "row", "stale", "missing_code", "in_page", "guard", "reversed"])
def test_uncertain_matrix_controller_requires_review(issue):
    data, parent, grid = grid_pair(same_block=issue == "same_page")
    logic = grid["Choices"]["8"]["DisplayLogic"]
    test = logic["0"]["0"]
    if issue == "same_page":
        data["SurveyElements"][-2]["Payload"][0]["BlockElements"].pop(1)
    if issue == "row":
        test["ChoiceLocator"] = "q://QIDused/SelectableChoice/999/1"
    if issue == "stale":
        test["LeftOperand"] = "q://QIDused/SelectableChoice/4/1"
    if issue == "missing_code":
        test.update(ChoiceLocator="q://QIDused/SelectedAnswerRecode/2", Operator="EqualTo", RightOperand="1")
        parent["RecodeValues"] = {"2": "1"}
    if issue == "in_page":
        logic["inPage"] = True
    if issue == "guard":
        parent["DisplayLogic"] = branch("QIDunknown", "1", [], "FL_test")["BranchLogic"]
    if issue == "reversed":
        data["SurveyElements"][-1]["Payload"]["Flow"].reverse()
    report = import_qsf(data)
    assert any(d.feature == "DisplayLogic" and d.source_id == "QIDrate" for d in report.diagnostics)


def test_correction_hides_followup_even_if_intermediate_answer_is_retained():
    from copy import deepcopy

    data, _, grid = grid_pair(same_block=True)
    grid["DisplayLogic"] = branch("QIDused", "2/1", [], "FL_test")["BranchLogic"]
    grid["Choices"]["8"]["DisplayLogic"] = branch("QIDused", "4/1", [], "FL_test")["BranchLogic"]
    later = deepcopy(data["SurveyElements"][1])
    later["PrimaryAttribute"] = "QIDagain"
    follow = later["Payload"]
    follow.update(QuestionID="QIDagain", DataExportTag="again")
    follow.pop("DisplayLogic")
    for row in follow["Choices"].values():
        row["DisplayLogic"] = branch("QIDrate", "8/1", [], "FL_test")["BranchLogic"]
    data["SurveyElements"].insert(2, later)
    data["SurveyElements"][-2]["Payload"][0]["BlockElements"] += [
        {"Type": "Page Break"}, {"Type": "Question", "QuestionID": "QIDagain"},
    ]
    report = import_qsf(data)
    assert not any(d.feature == "DisplayLogic" for d in report.diagnostics)
    saved = Survey.from_dict(report.survey.to_dict())
    rule, = saved.rule_collection.applicable_rules(2, before_rule=True)
    for bus, rail in [("No", "No"), ("Yes", "No"), ("No", "Yes")]:
        answers = {"used.answer": {"Bus": bus, "Rail": rail}, "rate.answer": {"row_8": "Low"}}
        assert rule.evaluate(answers) == ("Yes" in (bus, rail))


def test_flow_branch_checks_specific_filtered_row_after_an_edit():
    data, _, _ = grid_pair()
    extra = instrument([["details"]])["SurveyElements"]
    data["SurveyElements"].insert(2, extra[0])
    block = extra[1]["Payload"][0]
    block["ID"] = "BL_details"
    data["SurveyElements"][-2]["Payload"].append(block)
    child = {"Type": "Block", "ID": "BL_details", "FlowID": "FL_details"}
    data["SurveyElements"][-1]["Payload"]["Flow"].append(
        branch("QIDrate", "8/1", [child], "FL_test")
    )
    result = import_qsf(data)
    assert not any(d.feature == "BranchLogic" for d in result.diagnostics)
    survey = Survey.from_dict(result.survey.to_dict())
    rule, = survey.rule_collection.applicable_rules(2, before_rule=True)
    for bus in ["No", "Yes"]:
        # Rail keeps the grid visible after Bus is hidden.
        answers = {"used.answer": {"Bus": bus, "Rail": "No"}, "rate.answer": {"row_8": "Low"}}
        assert rule.evaluate(answers) == (bus == "Yes")


@pytest.mark.parametrize("together", [True, False])
def test_matrix_source_is_private_to_the_ordered_group(together):
    data, _, _ = grid_pair()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    other = instrument([["other"]])["SurveyElements"]
    data["SurveyElements"].insert(2, other[0])
    block = other[1]["Payload"][0]
    block["ID"] = "BL_other"
    data["SurveyElements"][-2]["Payload"].append(block)
    end = {"Type": "Block", "ID": "BL_other", "FlowID": "FL_other"}
    groups = [flow[:], [end]] if together else [[flow[0]], [flow[1], end]]
    flow[:] = [randomizer([
        {"Type": "Group", "FlowID": f"FL_group_{i}", "Flow": children}
        for i, children in enumerate(groups)
    ])]
    result = import_qsf(data)
    assert any(d.feature == "DisplayLogic" for d in result.diagnostics) != together
    if together:
        assert not any(d.feature == "Randomizer" for d in result.diagnostics)
        saved = Survey.from_dict(result.survey.to_dict())
        assert saved["rate"].render({"used": {"answer": {"Bus": "No"}}}).question_items == ["row_8"]


def write_in_pair(same_block=False):
    data, parent, grid = grid_pair(same_block=same_block)
    parent["Choices"]["4"].update(Display="Other", TextEntry="true")
    row = grid["Choices"]["3"]
    row["Display"] = "${q://QIDused/ChoiceTextEntryValue/4}"
    row["DisplayLogic"]["0"]["0"].update(
        Operator="NotEmpty", ChoiceLocator="q://QIDused/ChoiceTextEntryValue/4",
    )
    return data, parent, grid


@pytest.mark.parametrize("same_block", [True, False])
@pytest.mark.parametrize("multiple", [True, False])
def test_submitted_row_text_is_independent_of_its_column(same_block, multiple):
    data, parent, grid = write_in_pair(same_block)
    if multiple:
        parent["SubSelector"] = "MultipleAnswer"
    report = import_qsf(data)
    assert not any(d.feature in ("DisplayLogic", "PipedText") for d in report.diagnostics)
    saved = Survey.from_dict(report.survey.to_dict())
    field = report.questions[0]["row_text_questions"]["4"]
    rule, = saved.rule_collection.applicable_rules(2, before_rule=True)
    for bus, text in [("Yes", None), ("Yes", ""), ("No", ""), ("Yes", "{{ raw }}"), ("No", "Repeat")]:
        ratings = {"Bus": bus, "Other": "No"}
        if multiple:
            ratings = {k: [v] for k, v in ratings.items()}
        expected = {"row_8": "Repeat"} if bus == "No" else {}
        if text:
            expected["row_3"] = text
        assert rule.evaluate({"used.answer": ratings, field + ".answer": text}) == (not expected)
        if expected:
            answers = {"used": ratings, field: text}
            rendered = saved["rate"].render({k: {"answer": v} for k, v in answers.items()})
            assert rendered.item_labels == expected
            shuffled = resolve_question_data(
                rendered.to_dict(), answers, {}, item_randomization_seed=1
            )
            assert set(shuffled["question_items"]) == set(expected)
            assert shuffled["item_labels"] == expected


@pytest.mark.parametrize("case", ["bad_id", "missing", "stale", "unsubmitted", "required"])
def test_unavailable_matrix_write_in_keeps_row_review(case):
    data, parent, grid = write_in_pair(same_block=True)
    test = grid["Choices"]["3"]["DisplayLogic"]["0"]["0"]
    if case == "bad_id":
        test["QuestionIDFromLocator"] = "QIDwrong"
    elif case == "missing":
        test["ChoiceLocator"] = "q://QIDused/ChoiceTextEntryValue/2"
    elif case == "stale":
        test["LeftOperand"] = "q://QIDused/ChoiceTextEntryValue/2"
    elif case == "unsubmitted":
        del data["SurveyElements"][-2]["Payload"][0]["BlockElements"][1]
    else:
        parent["Choices"]["4"]["TextEntryForceResponse"] = "ON"
    result = import_qsf(data)
    assert any(d.source_id == "QIDrate" and d.feature == "DisplayLogic" for d in result.diagnostics)


def test_empty_write_in_can_show_an_alternate_statement():
    data, parent, grid = write_in_pair()
    row = grid["Choices"]["3"]
    row["Display"] = "No extra service"
    row["DisplayLogic"]["0"]["0"]["Operator"] = "Empty"
    survey = import_qsf(data).survey
    rule, = survey.rule_collection.applicable_rules(2, before_rule=True)
    for value in (None, "", "Other"):
        ratings = {"Bus": "Yes"}
        assert rule.evaluate({"used.answer": ratings, "used_text_4.answer": value}) == bool(value)
        if not value:
            item = survey["rate"].render({"used": {"answer": ratings}, "used_text_4": {"answer": value}})
            assert item.item_labels == {"row_3": "No extra service"}
