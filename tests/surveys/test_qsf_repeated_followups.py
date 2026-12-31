from copy import deepcopy
import json

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument
from tests.test_cli_qsf import invoke


def gate(number, children):
    qid = f"QID{number}"
    locator = f"q://{qid}/SelectableChoice/1"
    term = dict(
        Type="Expression",
        LogicType="Question",
        QuestionID=qid,
        QuestionIDFromLocator=qid,
        Operator="Selected",
        ChoiceLocator=locator,
        LeftOperand=locator,
    )
    logic = {"Type": "BooleanExpression", "0": {"Type": "If", "0": term}}
    return dict(
        Type="Branch", FlowID=f"FL_gate_{number}", BranchLogic=logic, Flow=children
    )


def example():
    groups = [["1", "2", "3"]]
    for prefix in ["1", "2", "3"]:
        groups.extend(
            [[prefix + "1", prefix + "2"], [prefix + "3", prefix + "4"], [prefix + "5"]]
        )
    data = instrument(groups)
    data["SurveyEntry"]["SurveyID"] = "SV_followups"
    for e in data["SurveyElements"][:-2]:
        q = e["Payload"]
        number = q["DataExportTag"]
        q.update(DataExportTag="q" + number, QuestionText="Describe the experience")
        if len(number) == 1 or number.endswith(("2", "4")):
            q.update(
                QuestionType="MC",
                Selector="SAVR",
                QuestionText="Any more?",
                Choices={"1": {"Display": "Yes"}, "2": {"Display": "No"}},
                ChoiceOrder=[1, 2],
            )
    root = data["SurveyElements"][-1]["Payload"]
    blocks = root["Flow"]
    root.update(FlowID="FL_root", Flow=[blocks[0]])
    for i, prefix in enumerate(["1", "2", "3"]):
        a, b, c = blocks[1 + 3 * i : 4 + 3 * i]
        last = gate(prefix + "4", [c])
        if i == 0:
            last = dict(
                Type="Branch",
                FlowID="FL_wrapper",
                BranchLogic={"Type": "BooleanExpression"},
                Flow=[last],
            )
        root["Flow"].append(gate(prefix, [a, gate(prefix + "2", [b, last])]))
    return data


def visible(survey, **answers):
    return not survey.rule_collection.skip_question_before_running(
        survey.question_name_to_index["q15"],
        {k + ".answer": v for k, v in answers.items()},
    )


def test_only_the_wrapper_is_inferred_and_explicit_decisions_win(tmp_path):
    data = example()
    original = deepcopy(data)
    report = import_qsf(data)
    assert data == original
    assert any(d.feature == "RepeatedFollowup" for d in report.diagnostics)
    assert not any(d.feature == "BranchLogic" for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    assert visible(survey, q1="Yes", q12="Yes", q14="Yes")
    for no in ("q1", "q12", "q14"):
        assert not visible(
            survey, **{k: "No" if k == no else "Yes" for k in ("q1", "q12", "q14")}
        )
    entry = report.empty_branch_conditions["FL_wrapper"]
    assert entry["take_branch"] is None
    denied = import_qsf(
        data, empty_branch_conditions={"FL_wrapper": dict(entry, take_branch=False)}
    )
    assert not visible(denied.survey, q1="Yes", q12="Yes", q14="Yes")
    assert not any(d.feature == "RepeatedFollowup" for d in denied.diagnostics)
    path = tmp_path / "study.qsf"
    path.write_text(json.dumps(data))
    _, receipt = invoke(path, tmp_path / "draft.ep")
    (record,) = receipt["data"]["repeated_followups"]
    assert record["source_qid"] == "QID14"
    assert record["peer_flow_ids"] == ["FL_gate_24", "FL_gate_34"]


@pytest.mark.parametrize(
    "case",
    [
        "one_peer",
        "different_panel",
        "different_repeat",
        "exit",
        "second_action",
        "different_gate",
        "wrong_source",
        "extra_condition",
        "script",
        "earlier",
    ],
)
def test_ambiguous_or_consequential_empty_tests_stay_unresolved(case):
    data = example()
    root = data["SurveyElements"][-1]["Payload"]["Flow"]
    series = root[1]["Flow"]
    parent = series[1]["Flow"]
    blank = parent[1]
    final = blank["Flow"][0]
    term = final["BranchLogic"]["0"]["0"]
    if case == "one_peer":
        root.pop()
    if case == "different_panel":
        for e in data["SurveyElements"]:
            if e.get("PrimaryAttribute") in ("QID31", "QID33", "QID35"):
                e["Payload"]["QuestionText"] = "Other question"
    if case == "different_repeat":
        data["SurveyElements"][7]["Payload"]["QuestionText"] = "Different item"
    if case == "exit":
        final["Flow"] = [dict(Type="EndSurvey", FlowID="FL_stop")]
    if case == "second_action":
        blank["Flow"].append(dict(Type="EndSurvey", FlowID="FL_stop"))
    if case == "different_gate":
        term["ChoiceLocator"] = term["LeftOperand"] = "q://QID14/SelectableChoice/2"
    if case == "wrong_source":
        blank["Flow"] = [gate("13", final["Flow"])]
    if case == "extra_condition":
        final["BranchLogic"]["0"]["1"] = deepcopy(term)
    if case == "script":
        data["SurveyElements"][4]["Payload"]["QuestionJS"] = "custom()"
    if case == "earlier":
        parent[1] = final
        blank["Flow"] = [series[1]]
        series[1] = blank
    report = import_qsf(data)
    assert not any(d.feature == "RepeatedFollowup" for d in report.diagnostics)
    assert any(d.feature == "BranchLogic" for d in report.diagnostics)
