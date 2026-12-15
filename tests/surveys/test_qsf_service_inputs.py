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


def allocated_source():
    from tests.surveys.test_qsf_native_randomization import instrument, randomizer

    data = instrument([["entry"], ["left"], ["right"], ["finish"]])
    root = data["SurveyElements"][-1]["Payload"]
    entry, *blocks, finish = root["Flow"]
    arms = []
    for i, block in enumerate(blocks):
        data["SurveyElements"][i + 1]["Payload"]["QuestionText"] = "Read ${e://Field/title}"
        locator = "q://QIDentry/ChoiceTextEntryValue"
        test = dict(Type="Expression", LogicType="Question", Operator="NotEmpty",
                    ChoiceLocator=locator, LeftOperand=locator, QuestionID="QIDentry",
                    QuestionIDFromLocator="QIDentry")
        call = dict(Type="WebService", FlowID=f"FL_call{i}", URL=f"https://example.invalid/private{i}",
                    RequestParams=[], ResponseMap=[{"key": "message", "value": "title"}])
        arms.append(dict(Type="Branch", FlowID=f"FL_arm{i}",
                         BranchLogic={"Type": "BooleanExpression", "0": {"Type": "If", "0": test}},
                         Flow=[call, block]))
    root["Flow"] = [entry, randomizer(arms, SubSet=1, EvenPresentation=True), finish]
    return data, arms


def test_service_allocation_keeps_independent_readers_and_reuses_reservations():
    from collections import Counter
    from edsl import Agent, AgentList, Model, Scenario

    data, _ = allocated_source()
    before = json.dumps(data)
    report = import_qsf(data, allocation_scope="test")
    assert json.dumps(data) == before
    assert report.humanize_schema
    survey = Survey.from_dict(json.loads(json.dumps(report.survey.to_dict())))
    plans = [a for a in report.assignments if a["kind"] == "service_scenario_input"]
    draw, = [a for a in report.assignments if a["kind"] == "balanced_allocation"]
    assert len(plans) == 2 and all(p["allocation_question"] == draw["question"] for p in plans)
    assert "private" not in json.dumps([plans, survey.to_dict()])
    scenario = Scenario({p["scenario_fields"]["title"]: "value" + p["alternative"] for p in plans})
    assert len(scenario) == 2
    agents = AgentList([Agent(traits={"respondent_id": str(i)}) for i in range(6)])

    def run():
        return survey.by(agents).by(scenario).by(Model("test", canned_response="ok")).run(
            cache=False, disable_remote_inference=True, disable_remote_cache=True,
            progress_bar=False, stop_on_exceptions=True,
        )

    assigned = {}
    for row in run():
        choice = row.answer[draw["question"]]
        assigned[row.agent.traits["respondent_id"]] = choice
        for p, name in zip(plans, ("left", "right")):
            reader = p["fields"]["title"]
            assert row.answer.get(reader) == ("value" + choice if p["alternative"] == choice else None)
            assert row.answer.get(name) == ("ok" if p["alternative"] == choice else None)
        assert row.answer["finish"] == "ok"
    assert Counter(assigned.values()) == {"0": 3, "1": 3}
    assert {row.agent.traits["respondent_id"]: row.answer[draw["question"]] for row in run()} == assigned
    assert survey.next_question("entry", {"entry": ""}).question_name == "finish"


@pytest.mark.parametrize("case", ["dynamic", "background", "conflict", "unused", "headers", "ambiguous"])
def test_untrusted_or_nonlocal_service_stays_in_review(case):
    data, arms = allocated_source()
    call = arms[0]["Flow"][0]
    if case == "dynamic":
        call["URL"] += "?id=${q://QIDentry/ChoiceTextEntryValue}"
    elif case == "background":
        call["FireAndForget"] = True
    elif case == "conflict":
        call["ResponseMap"].append({"key": "second", "value": "Title"})
    elif case == "unused":
        data["SurveyElements"][1]["Payload"]["QuestionText"] = "No field here"
    elif case == "headers":
        call["Headers"] = [{"key": "token", "value": "secret"}]
    else:
        call["FlowID"] = arms[1]["Flow"][0]["FlowID"]
    report = import_qsf(data, allocation_scope="test")
    assert any(d.feature == "Randomizer" for d in report.diagnostics)
    assert not report.survey._state_before_writes


def test_query_response_uses_current_field_and_preserves_literal_prompt():
    data, flow = service_source()
    flow[2].update(Method="GET", SchemaVersion=0)
    data["SurveyElements"][1]["Payload"]["QuestionText"] = "Result ${e://Field/site}"
    report = import_qsf(data)
    plan, = [a for a in report.assignments if a.get("kind") == "service_scenario_input"]
    survey = Survey.from_dict(report.survey.to_dict())
    name = plan["request_fields"]["member"]
    reader = plan["fields"]["site"]
    for value in ("7", "007"):
        scenario = {plan["expected_fields"]["member"]: value,
                    plan["scenario_fields"]["site"]: "{{ entry.answer }}"}
        result = survey[reader].answer_question_directly({"scenario": scenario, name: {"answer": "007"}})
        if value == "7":
            assert result["answer"] == ""
        else:
            assert survey["followup"].render({reader: result, "entry": {"answer": "secret"}}).question_text == (
                "Result {{ entry.answer }}"
            )


def test_service_exit_does_not_require_unused_stimulus_text():
    data, flow = service_source()
    flow[2].update(Method="GET", SchemaVersion=0)
    flow[2]["ResponseMap"].append({"key": "prompt", "value": "stimulus"})
    data["SurveyElements"][2]["Payload"]["QuestionText"] = "Read ${e://Field/site} ${e://Field/stimulus}"
    report = import_qsf(data)
    plan, = [a for a in report.assignments if a.get("kind") == "service_scenario_input"]
    assert plan["skip_on_exit"] == {"stimulus": flow[3]["FlowID"]}
    survey = Survey.from_dict(report.survey.to_dict())
    status = plan["fields"]["site"]
    reader = plan["fields"]["stimulus"]
    assert survey.next_question(status, {status: "0"}).question_name == "followup"
    assert survey.next_question(status, {status: "1"}).question_name == reader
    assert survey.next_question(reader, {reader: ""}) == EndOfSurvey
