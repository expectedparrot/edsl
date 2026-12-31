"""Run imported quota branches with native EDSL rules and persisted state."""

from copy import deepcopy

import pytest

from edsl import Survey
from edsl.coop.coop_humanize_schema import validate_humanize_schema
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_stratified_allocation import branch, run, source


def quota_survey(limit=1):
    data = source()
    root = data["SurveyElements"][-1]["Payload"]
    intro, *_, main = root["Flow"]
    early = {
        "Type": "EndSurvey",
        "FlowID": "FL_over",
        "EndingType": "Advanced",
        "Options": {
            "SurveyTermination": "DefaultMessage",
            "ResponseFlag": "QuotaMet",
            "CountQuotas": "No",
        },
    }
    screen = branch("QIDgender", 1, [early], "FL_check")
    logic = screen["BranchLogic"]
    count_if = deepcopy(logic)
    logic["0"]["1"] = {
        "Type": "Expression",
        "LogicType": "Quota",
        "QuotaID": "QO_A",
        "Operator": "QuotaMet",
        "LeftOperand": "qo://QO_A/QuotaMet",
        "Conjunction": "And",
    }
    root["Flow"] = [intro, screen, main]
    data["SurveyElements"].extend(
        [
            {
                "Element": "QG",
                "PrimaryAttribute": "QG_1",
                "Payload": {"MultipleMatch": "PlaceInAll", "Quotas": ["QO_A"]},
            },
            {
                "Element": "QO",
                "PrimaryAttribute": "QO_A",
                "Payload": {
                    "LogicType": "Simple",
                    "QuotaAction": "ForBranching",
                    "ID": "QO_A",
                    "Logic": count_if,
                    "Occurrences": limit,
                    "Count": limit,
                },
            },
        ]
    )
    return data


def test_demographic_quota_after_reload(tmp_path):
    data = quota_survey()
    original = deepcopy(data)
    result = import_qsf(data, allocation_scope="demo")
    assert data == original
    assert not result.diagnostics
    (plan,) = result.quotas
    (early,) = result.flow_endings
    path = tmp_path / "quota.ep"
    result.survey.git.save(path)
    survey = Survey.git.load(path, sync_coop=False)
    validate_humanize_schema(survey, result.humanize_schema)

    def respond(rid, group):
        return run(survey, [(rid, group, "")])[0].answer

    first = respond("1", "Woman")
    assert first["end"] == "ok" and first[plan["question"]] == "counted"
    full = respond("2", "Woman")
    assert full[early["question"]] == "QuotaMet" and full.get("end") is None
    other = respond("3", "Man")
    assert other["end"] == "ok" and other.get(plan["question"]) is None


def test_literal_at_explicit_end_and_excluded_exit():
    data = quota_survey()
    root = next(e["Payload"] for e in data["SurveyElements"] if e["Element"] == "FL")
    quota = data["SurveyElements"][-1]["Payload"]
    quota["Logic"]["0"]["0"] = {
        "Type": "Expression",
        "LogicType": "EmbeddedField",
        "LeftOperand": "finished",
        "Operator": "EqualTo",
        "RightOperand": "yes",
    }
    root["Flow"].extend(
        [
            {
                "Type": "EmbeddedData",
                "FlowID": "FL_value",
                "EmbeddedData": [
                    {"Type": "Custom", "Field": "finished", "Value": "yes"}
                ],
            },
            {
                "Type": "EndSurvey",
                "FlowID": "FL_done",
                "EndingType": "Advanced",
                "Options": {
                    "CountQuotas": "Yes",
                    "SurveyTermination": "DefaultMessage",
                },
            },
        ]
    )
    result = import_qsf(data, allocation_scope="literal")
    assert not result.diagnostics
    (plan,) = result.quotas
    assert plan["excluded_endings"] == ["FL_over"]
    assert plan["condition"] == "True"
    first = run(result.survey, [("A", "Man", "")])[0].answer
    assert first[plan["question"]] == "counted"
    second = run(result.survey, [("B", "Woman", "")])[0].answer
    assert second[result.flow_endings[0]["question"]] == "QuotaMet"
    assert second.get(plan["question"]) is None


@pytest.mark.parametrize(
    "change",
    [
        {"LogicType": "Cross"},
        {"QuotaAction": "DontDisplayQuestion"},
        {"QuotaSchedule": {"reset": "daily"}},
        {"Occurrences": True},
        {"Occurrences": -1},
        {"QuotaRealm": "Project"},
        {"ActionInfo": {"custom": True}},
    ],
)
def test_unsupported_settings_remain_in_review(change):
    data = quota_survey()
    data["SurveyElements"][-1]["Payload"].update(change)
    report = import_qsf(data, allocation_scope="study")
    assert not report.quotas
    assert {"QO", "BranchLogic", "EndSurvey"} <= {d.feature for d in report.diagnostics}


def test_scope_required():
    report = import_qsf(quota_survey())
    assert not report.quotas
    assert any(d.feature == "QO" for d in report.diagnostics)


def test_unresolved_exit_or_count_condition_never_writes():
    for field in ("Logic", "BranchLogic", "Options"):
        data = quota_survey()
        root = next(
            e["Payload"] for e in data["SurveyElements"] if e["Element"] == "FL"
        )
        check = root["Flow"][1]
        if field == "Logic":
            data["SurveyElements"][-1]["Payload"]["Logic"]["0"]["0"][
                "QuestionID"
            ] = "unknown"
        elif field == "BranchLogic":
            check["BranchLogic"]["0"]["1"]["QuotaID"] = "QO_missing"
        else:
            check["Flow"][0]["Options"].update(IgnoreResponse="Yes", ResponseSummary="Yes")
        report = import_qsf(data, allocation_scope="unsupported")
        assert any(d.feature == "Quota" for d in report.diagnostics)
        assert not report.survey._state_before_writes


def test_two_counters_and_nonmatching_segment():
    data = quota_survey()
    root = next(e["Payload"] for e in data["SurveyElements"] if e["Element"] == "FL")
    second = deepcopy(root["Flow"][1])
    second["FlowID"] = "FL_check_B"
    second["Flow"][0]["FlowID"] = "FL_full_B"
    tests = second["BranchLogic"]["0"]
    tests["0"]["ChoiceLocator"] = "q://QIDgender/SelectableChoice/2"
    tests["1"].update(QuotaID="QO_B", LeftOperand="qo://QO_B/QuotaMet")
    root["Flow"].insert(2, second)
    data["SurveyElements"][-2]["Payload"]["Quotas"].append("QO_B")
    definition = deepcopy(data["SurveyElements"][-1])
    definition["PrimaryAttribute"] = definition["Payload"]["ID"] = "QO_B"
    definition["Payload"]["Logic"]["0"]["0"] = tests["0"]
    data["SurveyElements"].append(definition)
    broken = deepcopy(data)
    broken["SurveyElements"][-1]["Payload"]["Logic"]["0"]["0"] = {"Type": "Unknown"}
    draft = import_qsf(broken, allocation_scope="segments")
    assert any(d.feature == "Quota" for d in draft.diagnostics)
    assert not draft.survey._state_before_writes

    result = import_qsf(data, allocation_scope="segments")
    assert not result.diagnostics
    for i, label in enumerate(["Woman", "Man"]):
        answer = run(result.survey, [(str(i), label, "")])[0].answer
        assert answer["end"] == "ok"
        assert answer[result.quotas[i]["question"]] == "counted"
        assert answer.get(result.quotas[1 - i]["question"]) is None
    for i, label in enumerate(["Woman", "Man"]):
        answer = run(result.survey, [(str(i + 2), label, "")])[0].answer
        assert answer.get("end") is None
        assert answer[result.flow_endings[i]["question"]] == "QuotaMet"


def test_zero_quota_starts_full():
    result = import_qsf(quota_survey(0), allocation_scope="closed")
    answer = run(result.survey, [("A", "Woman", "")])[0].answer
    assert answer[result.flow_endings[0]["question"]] == "QuotaMet"
    assert answer.get("end") is None


def test_duration_screen_uses_a_single_snapshot():
    data = quota_survey()
    root = next(e["Payload"] for e in data["SurveyElements"] if e["Element"] == "FL")
    screen = deepcopy(root["Flow"][1])
    screen["FlowID"] = "FL_speed"
    screen["Flow"][0]["FlowID"] = "FL_speed_end"
    screen["Flow"][0]["Options"]["ResponseFlag"] = "Screened"
    screen["BranchLogic"]["0"] = {
        "Type": "If",
        "0": {
            "Type": "Expression",
            "LogicType": "EmbeddedField",
            "LeftOperand": "Q_TotalDuration",
            "Operator": "LessThan",
            "RightOperand": "190",
            "_HiddenExpression": False,
        },
    }
    root["Flow"].append(screen)
    result = import_qsf(data, allocation_scope="clock")
    assert not result.diagnostics
    field = result.humanize_schema["survey"]["elapsed_seconds_field"]
    question = result.survey["qsf_duration"]
    for seconds in (-1, 189, 190, "190", None):
        value = question.answer_question_directly({"scenario": {field: seconds}})[
            "answer"
        ]
        assert value == (seconds if type(seconds) is int else -1)
