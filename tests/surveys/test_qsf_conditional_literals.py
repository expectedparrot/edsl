from copy import deepcopy

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_stratified_allocation import branch, run, source


def field_node(flow_id, value):
    return {
        "Type": "EmbeddedData",
        "FlowID": flow_id,
        "EmbeddedData": [{"Field": "site", "Type": "Custom", "Value": value}],
    }


def conditional_source():
    data = source(nested=True)
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    intro, end = flow[0], flow[-1]
    first = branch("QIDgender", 1, [field_node("FL_one", "001")], "FL_first")
    second = branch("QIDage", 2, [field_node("FL_two", "002")], "FL_second")
    gated = branch("QIDage", 1, [end], "FL_gate")
    gated["BranchLogic"]["0"]["0"] = {
        "Type": "Expression",
        "LogicType": "EmbeddedField",
        "LeftOperand": "site",
        "Operator": "EqualTo",
        "RightOperand": "002",
    }
    flow[:] = [intro, first, second, gated]
    return data, flow


def test_later_writes_keep_or_replace_the_previous_value(tmp_path):
    data, flow = conditional_source()
    original = deepcopy(flow)
    report = import_qsf(data)
    assert flow == original and report.scenario_list is None
    one, two = report.assignments
    assert one["branch_flow_id"] == "FL_first" and two["branch_flow_id"] == "FL_second"
    path = str(tmp_path / "conditional.ep")
    report.survey.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    for result in run(
        survey,
        [
            ("both", "Woman", "Older"),
            ("first", "Woman", "Younger"),
            ("last", "Man", "Older"),
            ("neither", "Man", "Younger"),
        ],
    ):
        a = result.answer
        first = a["gender"] == "Woman"
        second = a["age"] == "Older"
        assert a[one["fields"]["site"]] == ("001" if first else "")
        assert a[two["fields"]["site"]] == ("002" if second else "001" if first else "")
        assert (a.get("end") == "ok") == second


@pytest.mark.parametrize("case", ["unresolved", "external", "script"])
def test_unknown_writes_do_not_supply_later_branch_inputs(case):
    data, flow = conditional_source()
    if case == "unresolved":
        flow[2]["BranchLogic"]["0"]["0"]["Operator"] = "Unknown"
    elif case == "external":
        flow.insert(
            0,
            {
                "Type": "EmbeddedData",
                "EmbeddedData": [{"Field": "site", "Type": "Recipient"}],
            },
        )
    else:
        data["SurveyElements"][0]["Payload"]["QuestionJS"] = "updateFields();"
    report = import_qsf(data)
    assert any(
        d.source_id == "FL_gate" and d.feature == "BranchLogic"
        for d in report.diagnostics
    )


def test_write_and_visible_block_share_the_branch_in_an_ordered_group():
    data, flow = conditional_source()
    first = flow[1]
    end = flow.pop()["Flow"][0]
    first["Flow"].append(end)
    flow[1] = {"Type": "Group", "FlowID": "FL_group", "Flow": [first]}
    question = next(
        e["Payload"]
        for e in data["SurveyElements"]
        if e["Element"] == "SQ" and e["Payload"]["DataExportTag"] == "end"
    )
    question["QuestionText"] = "Site ${e://Field/site}"
    report = import_qsf(data)
    one, two = report.assignments
    assert (
        one["fields"]["site"] + ".answer"
        in report.survey.questions[
            report.survey.question_names.index("end")
        ].question_text
    )
    for result in run(
        report.survey, [("first", "Woman", "Younger"), ("last", "Man", "Older")]
    ):
        assert (result.answer.get("end") == "ok") == (
            result.answer["gender"] == "Woman"
        )
        assert result.answer[two["fields"]["site"]] == (
            "001" if result.answer["gender"] == "Woman" else "002"
        )
