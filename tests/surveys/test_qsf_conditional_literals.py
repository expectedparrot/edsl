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


@pytest.mark.parametrize("metadata", [{}, {"FlowOnly": False}])
def test_later_writes_keep_or_replace_the_previous_value(tmp_path, metadata):
    data, flow = conditional_source()
    for node in flow[1:3]:
        node["Flow"][0]["EmbeddedData"][0].update(metadata)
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


@pytest.mark.parametrize("case", ["unresolved", "external", "script", "flow_only"])
def test_unknown_writes_do_not_supply_later_branch_inputs(case):
    data, flow = conditional_source()
    if case == "unresolved":
        flow[2]["BranchLogic"]["0"]["0"]["Operator"] = "Unknown"
    elif case == "flow_only":
        flow[2]["Flow"][0]["EmbeddedData"][0]["FlowOnly"] = True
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


def stratified_rows(even):
    from tests.surveys.test_qsf_native_randomization import randomizer

    data, flow = conditional_source()
    for i, branch_node in enumerate(flow[1:3]):
        values = ("001", "003") if i == 0 else ("002", "004")
        rows = [field_node(f"FL_row_{i}_{j}", value) for j, value in enumerate(values)]
        branch_node["Flow"] = [
            randomizer(rows, f"FL_draw_{i}", SubSet=1, EvenPresentation=even)
        ]
    return data, flow


@pytest.mark.parametrize("even", [True, False])
def test_skipped_stratum_preserves_prior_row_and_reached_stratum_replaces_it(
    tmp_path, even
):
    data, _ = stratified_rows(even)
    report = import_qsf(data, allocation_scope="strata")
    one, two = report.assignments
    assert (one["flow_id"], two["flow_id"]) == ("FL_draw_0", "FL_draw_1")
    path = str(tmp_path / "strata.ep")
    report.survey.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    profiles = [
        ("both", "Woman", "Older"),
        ("first", "Woman", "Younger"),
        ("last", "Man", "Older"),
        ("neither", "Man", "Younger"),
    ]
    for row in run(survey, profiles):
        a = row.answer
        first, last = a["gender"] == "Woman", a["age"] == "Older"
        prior = a[one["fields"]["site"]]
        value = a[two["fields"]["site"]]
        assert prior in ({"001", "003"} if first else {""})
        assert value in ({"002", "004"} if last else {prior})
        assert (a.get("end") == "ok") == (value == "002")
        for draw, reached in [(one, first), (two, last)]:
            assert (a.get(draw.get("question") or draw["draw"]) is not None) == reached


@pytest.mark.parametrize("change", ["unknown_gate", "recipient", "dynamic_row"])
def test_uncertain_stratum_prevents_using_an_earlier_value(change):
    data, flow = stratified_rows(True)
    if change == "unknown_gate":
        flow[2]["BranchLogic"]["0"]["0"]["Operator"] = "Unknown"
    elif change == "recipient":
        flow.insert(
            0,
            {
                "Type": "EmbeddedData",
                "EmbeddedData": [{"Field": "site", "Type": "Recipient"}],
            },
        )
    else:
        flow[2]["Flow"][0]["Flow"][1]["EmbeddedData"][0]["Value"] = "${e://Field/other}"
    report = import_qsf(data, allocation_scope="strata")
    assert any(
        d.source_id == "FL_gate" and d.feature == "BranchLogic"
        for d in report.diagnostics
    )
