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


def lookup_source():
    data, flow = service_source()
    body = {"code": "${e://Field/member}", "private": "secret"}
    flow[2].update(Method="POST", SchemaVersion=0, ContentType="application/json",
                   RequestParams=[], Body=body, Headers=[],
                   EditBodyParams=[dict(key=k, value=v) for k, v in body.items()])
    return data, flow


def test_json_lookup_requires_matching_text_for_current_field_and_never_embeds_secrets():
    data, _ = lookup_source()
    report = import_qsf(data)
    plan, = [a for a in report.assignments if a.get("kind") == "service_scenario_input"]
    saved = Survey.from_dict(report.survey.to_dict())
    assert "secret" not in json.dumps([plan, saved.to_dict()])
    name = plan["request_fields"]["member"]
    expected = plan["expected_fields"]["member"]
    reader = plan["fields"]["site"]
    for code in (None, "", " ", 7, "7", "007", "007 "):
        scenario = {expected: code, plan["scenario_fields"]["site"]: "0"}
        value = saved[reader].answer_question_directly(
            {"scenario": scenario, name: {"answer": "007"}}
        )["answer"]
        if code == "007":
            assert value == "0"
            assert saved.next_question(reader, {reader: value}).question_name == "followup"
        else:
            assert value == ""
            assert saved.next_question(reader, {reader: value}) == EndOfSurvey


@pytest.mark.parametrize("change", ["inconsistent", "duplicate", "dynamic", "unknown", "header", "wrong_type"])
def test_json_request_rejects_unresolved_inputs(change):
    data, flow = lookup_source()
    request = flow[2]
    if change == "inconsistent":
        request["Body"]["code"] = "other"
    if change == "duplicate":
        request["EditBodyParams"].append(request["EditBodyParams"][0])
    if change in ("dynamic", "unknown"):
        v = "${q://QIDentry/ChoiceTextEntryValue}" if change == "dynamic" else "${e://Field/missing}"
        request["EditBodyParams"][0]["value"] = request["Body"]["code"] = v
    if change == "header":
        request["Headers"] = [{"key": "x", "value": "${e://Field/member}"}]
    if change == "wrong_type":
        request["ContentType"] = "text/plain"
    report = import_qsf(data)
    assert not any(a.get("kind") == "service_scenario_input" for a in report.assignments)
    assert any(d.feature == "BranchLogic" for d in report.diagnostics)


def test_session_ip_response_distinguishes_missing_provider_from_explicit_blank():
    from copy import deepcopy

    data, flow = service_source()
    call = flow[2]
    call.update(Method="GET", SchemaVersion=0, RequestParams=[],
                URL="https://example.invalid/${loc://IPAddress}",
                Headers=[{"key": "example", "value": "private-token"}])
    extra = deepcopy(flow[3])
    extra["FlowID"] = "FL_blank"
    extra["Flow"] = [flow.pop()]
    extra["BranchLogic"]["0"]["0"].update(Operator="Empty", RightOperand="")
    flow.append(extra)
    report = import_qsf(data)
    plan, = [a for a in report.assignments if a.get("kind") == "service_scenario_input"]
    assert plan["requires_session_ip_provider"] and plan["allow_empty"] == ["site"]
    saved = Survey.from_dict(report.survey.to_dict())
    assert "private-token" not in json.dumps([plan, saved.to_dict()])
    check = plan["presence_checks"]["site"]
    reader = plan["fields"]["site"]
    assert saved.get_question_group(reader)
    assert saved.get_question_group(check) != saved.get_question_group(reader)
    column = plan["scenario_fields"]["site"]
    for value in (None, False, 0, "", "US"):
        row = {column: value} if value is not None else {}
        ok = saved[check].answer_question_directly({"scenario": row})["answer"]
        target = saved.next_question(check, {check: ok})
        if isinstance(value, str):
            assert target.question_name == reader
            assert saved[reader].answer_question_directly({"scenario": row})["answer"] == value
        else:
            assert target == EndOfSurvey
