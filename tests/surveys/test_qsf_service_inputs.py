"""A mapped service result controls a branch without sending the source request."""

import json

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from edsl.surveys.base import EndOfSurvey
from tests.surveys.test_qsf_recipient_scenarios import source


def service_source():
    data, field, test = source()
    field["Field"] = "member"
    test.update(Operator="EqualTo", RightOperand="0")
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    flow.insert(2, dict(
        Type="WebService", FlowID="FL_check", URL="https://example.invalid/private",
        RequestParams=[{"key": "id", "value": "${e://Field/member}"}],
        ResponseMap=[{"key": "decision", "value": "site"}], FireAndForget=False,
    ))
    flow[3]["Flow"].append({"Type": "EndSurvey", "FlowID": "FL_stop"})
    return data, flow


@pytest.mark.parametrize("extended", [False, True])
def test_service_result_stops_or_continues_after_reload(extended):
    data, flow = service_source()
    if extended:
        flow[2].update(Method="POST", Body=[], Headers=[], EditBodyParams=[], ContentType="application/json")
    report = import_qsf(data)
    assert any(d.feature == "WebService" for d in report.diagnostics)
    assert not any(d.feature in ("BranchLogic", "EndSurvey") for d in report.diagnostics)
    plan, = [a for a in report.assignments if a.get("kind") == "service_scenario_input"]
    assert plan["response_keys"] == {"site": "decision"}
    assert "private" not in json.dumps(plan)
    column, reader = plan["scenario_fields"]["site"], plan["fields"]["site"]
    survey = Survey.from_dict(json.loads(json.dumps(report.survey.to_dict())))
    assert survey.question_names.index("entry") < survey.question_names.index(reader)
    stop, = report.flow_endings
    for value in (None, False, 0, {}, [], "", "   ", "0", "1"):
        row = {"site": "1"}  # A contact field cannot supply the service value.
        if value is not None:
            row[column] = value
        answer = survey[reader].answer_question_directly({"scenario": row})["answer"]
        target = survey.next_question_with_instructions(reader, {reader: answer})
        if value not in ("0", "1"):
            assert answer == "" and target == EndOfSurvey
        elif value == "1":
            assert answer == "1" and target.question_name == "end"
        else:
            assert answer == "0" and target.question_name == "followup"
            name = stop["question"]
            assert survey.next_question(name, {name: "end"}) == EndOfSurvey


@pytest.mark.parametrize("case", [
    "nested", "before", "dynamic", "rewrite", "duplicate", "ambiguous", "script",
    "unknown", "body", "header", "background", "reserved", "missing", "empty",
])
def test_service_input_requires_an_unambiguous_precomputed_result(case):
    data, flow = service_source()
    call = flow[2]
    test = flow[3]["BranchLogic"]["0"]["0"]
    if case == "nested":
        flow[2] = dict(Type="Group", FlowID="FL_nested", Flow=[call])
    elif case == "before":
        flow[2], flow[3] = flow[3], flow[2]
    elif case == "dynamic":
        call["RequestParams"][0]["value"] = "${q://QIDentry/ChoiceTextEntryValue}"
    elif case == "rewrite":
        flow.append(dict(Type="EmbeddedData", FlowID="FL_write", EmbeddedData=[
            dict(Field="member", Type="Custom", Value="later")
        ]))
    elif case == "duplicate":
        flow.append(dict(call, FlowID="FL_other"))
    elif case == "ambiguous":
        call["ResponseMap"].append(dict(key="alt", value="SITE"))
    elif case == "script":
        data["SurveyElements"][0]["Payload"]["QuestionJS"] = "run();"
    elif case == "unknown":
        call["SchemaVersion"] = 42
    elif case == "body":
        call["Body"] = ["response"]
    elif case == "header":
        call["Headers"] = [{"value": "secret"}]
    elif case == "background":
        call["FireAndForget"] = True
    elif case == "reserved":
        test["LeftOperand"] = call["ResponseMap"][0]["value"] = "UserAgent"
    elif case == "missing":
        del call["ResponseMap"]
    else:
        test.update(Operator="Empty", RightOperand="")
    report = import_qsf(data)
    assert not any(a.get("kind") == "service_scenario_input" for a in report.assignments)
    assert any(d.feature == "WebService" for d in report.diagnostics)
