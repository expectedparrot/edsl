"""Submitted-page jumps, exposure guards and first-match completion checks."""

from copy import deepcopy

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_direct_quotas import automatic
from tests.surveys.test_qsf_matrix_statement_order import cell_branch_source
from tests.surveys.test_qsf_native_randomization import instrument
from tests.surveys.test_qsf_stratified_allocation import branch, exposure_route, run, source


def jump(qid, choice, target, condition="Selected"):
    return dict(ChoiceLocator=f"q://{qid}/SelectableChoice/{choice}",
                Condition=condition, SkipToDestination=target)


@pytest.mark.parametrize("multiple", [False, True])
def test_opposite_matrix_jumps_use_submitted_cells(multiple):
    data = instrument([["rating", "middle", "last"], ["finish"]])
    elements = data["SurveyElements"]
    raw = elements[0]["Payload"] = cell_branch_source()["SurveyElements"][0]["Payload"]
    raw.pop("Randomization")
    if multiple:
        raw["SubSelector"] = "MultipleAnswer"
    rows = elements[-2]["Payload"][0]["BlockElements"]
    rows[0]["SkipLogic"] = [
        jump("QIDrating", "8/3", "QIDlast"),
        jump("QIDrating", "8/3", "ENDOFBLOCK", "NotSelected"),
    ]
    report = import_qsf(data)
    assert [s["status"] for s in report.skips] == ["compiled", "compiled"]
    survey = Survey.from_dict(report.survey.to_dict())
    for answer, expected in [
        ({"Bob's {item}": ["Low"] if multiple else "Low"}, ["last"]),
        ({"Bob's {item}": ["High"] if multiple else "High"}, []),
        ({}, ["middle", "last"]),
    ]:
        assert exposure_route(survey, {"rating": answer}) == ["rating", *expected, "finish"]
    rows[0]["SkipLogic"][0]["ChoiceLocator"] += "/unknown"
    assert all(s["status"] == "review" for s in import_qsf(data).skips)


@pytest.mark.parametrize("operator,match", [("Selected", "Younger"), ("NotSelected", "Older")])
def test_flow_branch_ignores_bypassed_choice_after_edit(operator, match):
    data = instrument([["gender", "age"], ["feedback"], ["finish"]])
    elements = data["SurveyElements"]
    elements[:2] = source(nested=True)["SurveyElements"][:2]
    rows = elements[-2]["Payload"][0]["BlockElements"]
    rows[0]["SkipLogic"] = [jump("QIDgender", "1", "ENDOFBLOCK")]
    flow = elements[-1]["Payload"]["Flow"]
    flow[1] = branch("QIDage", 1, [flow[1]], "FL_seen")
    flow[1]["BranchLogic"]["0"]["0"]["Operator"] = operator
    result = import_qsf(data)
    survey = Survey.from_dict(result.survey.to_dict())
    assert exposure_route(survey, {"gender": "Man", "age": match}) == [
        "gender", "age", "feedback", "finish"
    ]
    for values in ({"gender": "Woman"}, {"gender": "Woman", "age": match}):
        assert exposure_route(survey, values) == ["gender", "finish"]


def test_displayed_negative_after_jump():
    data = instrument([["gender", "age"], ["feedback"], ["finish"]])
    elements = data["SurveyElements"]
    elements[:2] = source(nested=True)["SurveyElements"][:2]
    rows = elements[-2]["Payload"][0]["BlockElements"]
    rows[0]["SkipLogic"] = [jump("QIDgender", "1", "ENDOFBLOCK")]
    flow = elements[-1]["Payload"]["Flow"]
    flow[1] = branch("QIDage", 1, [flow[1]], "FL_seen")
    tests = flow[1]["BranchLogic"]["0"]
    tests["0"]["Operator"] = "NotSelected"
    tests["1"] = dict(tests["0"], Operator="Displayed", Conjunction="And",
                      LeftOperand="q://QIDage/ChoiceDisplayed/1")
    result = import_qsf(data)
    assert not any(d.feature == "BranchLogic" for d in result.diagnostics)
    survey = Survey.from_dict(result.survey.to_dict())
    for gender, age, feedback in [("Woman", "Older", False), ("Man", "Older", True),
                                  ("Man", "Younger", False), ("Woman", None, False)]:
        path = exposure_route(survey, dict(gender=gender, age=age))
        assert ("feedback" in path) == feedback


def either_page():
    data = automatic(CountQuotas="No")
    elements = data["SurveyElements"]
    age = deepcopy(source(nested=True)["SurveyElements"][1])
    elements.insert(1, age)
    rows = next(e["Payload"] for e in elements if e["Element"] == "BL")[0]["BlockElements"]
    rows.extend([{"Type": "Page Break"}, {"Type": "Question", "QuestionID": "QIDage"}])
    tests = elements[-1]["Payload"]["Logic"]["0"]
    tests["1"] = dict(tests["0"], QuestionID="QIDage", Conjunction="Or",
                      ChoiceLocator="q://QIDage/SelectableChoice/1")
    return data


@pytest.mark.parametrize("first", ["Man", "Woman"])
def test_first_matching_page_writes_once(first):
    result = import_qsf(either_page(), allocation_scope="pages")
    assert not result.diagnostics
    plan, = result.quotas
    early, late = plan["checks"]
    survey = Survey.from_dict(result.survey.to_dict())
    row, = run(survey, [("1", first, "Younger")])
    check = early if first == "Woman" else late
    assert row.answer[check["question"]] == "open"
    assert not row.answer.get((late if first == "Woman" else early)["question"])
    assert row.answer[plan["question"]] == "counted"
    for gender, stop in [("Man", late), ("Woman", early)]:
        row, = run(survey, [("2" + gender, gender, "Younger")])
        assert row.answer[stop["exit_question"]] == "QuotaMet"
        assert not row.answer.get(plan["question"])
        assert not row.answer.get("end")



def test_multiple_page_counter_rejects_counting_exit():
    data = either_page()
    data["SurveyElements"][-1]["Payload"]["EndSurveyOptions"]["CountQuotas"] = "Yes"
    result = import_qsf(data, allocation_scope="pages")
    assert any(d.feature == "Quota" for d in result.diagnostics)


def test_matching_page_before_block_jump_and_panel_calculation(tmp_path):
    import json
    from click.testing import CliRunner
    from edsl.__main__ import app

    data = either_page()
    elements = data["SurveyElements"]
    follow = instrument([["route", "tail"]])["SurveyElements"][:2]
    follow[0]["Payload"].update(QuestionType="MC", Selector="SAVR", ChoiceOrder=["1", "2"],
                                Choices={"1": {"Display": "Exit"}, "2": {"Display": "Stay"}})
    elements[:0] = follow
    rows = next(e["Payload"] for e in elements if e["Element"] == "BL")[0]["BlockElements"]
    rows.extend([
        {"Type": "Question", "QuestionID": "QIDroute",
         "SkipLogic": [jump("QIDroute", "1", "ENDOFBLOCK")]},
        {"Type": "Question", "QuestionID": "QIDtail"},
    ])
    flow = next(e["Payload"] for e in elements if e["Element"] == "FL")["Flow"]
    flow.insert(0, {"Type": "EmbeddedData", "FlowID": "FL_codes", "EmbeddedData": [
        {"Type": "Recipient", "Field": "person"},
        {"Type": "Recipient", "Field": "offset"},
        {"Type": "Custom", "Field": "code", "Value": "$e{(17*${e://Field/person})-${e://Field/offset}}"},
        {"Type": "Custom", "Field": "wave", "Value": "2"},
    ]})
    path = tmp_path / "screen.qsf"
    path.write_text(json.dumps(data))
    run_cli = CliRunner().invoke(app, ["surveys", "import-qsf", str(path),
                                      "--allocation-scope", "test", "--output", str(tmp_path / "screen.ep")])
    assert run_cli.exit_code == 0, run_cli.output
    summary = json.loads(run_cli.output)["data"]
    assert summary["multi_page_quota_guide"].endswith("/multi-page-quotas.md")
    assert summary["recipient_differences"][0]["field_inputs"] == {"person": "qsf_person", "offset": "qsf_offset"}
    jump_plan, = summary["deferred_jumps"]
    checks = summary["completion_quotas"][0]["checks"]
    survey = Survey.git.load(str(tmp_path / "screen.ep"), sync_coop=False)
    order = survey.question_names
    assert order.index("route") < order.index(checks[1]["exit_question"]) < order.index(jump_plan["after_check"]) < order.index("tail")
    for left, right, expected in [("002", "4", "30"), ("0", "3", "-3"), ("", "4", ""), ("1", "4.5", "")]:
        args = {"qsf_person": {"answer": left}, "qsf_offset": {"answer": right}}
        assert survey["qsf_code"].answer_question_directly(args)["answer"] == expected
