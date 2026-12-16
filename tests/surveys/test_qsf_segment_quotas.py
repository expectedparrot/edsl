"""Segment checks belong to the reached assignment, including on a saved survey."""

from copy import deepcopy
import json

import pytest
from click.testing import CliRunner

from edsl import Survey
from edsl.__main__ import app
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_direct_quotas import automatic
from tests.surveys.test_qsf_piped_writes import write
from tests.surveys.test_qsf_stratified_allocation import branch, run


def second_counter(data):
    group, first = data["SurveyElements"][-2:]
    extra = deepcopy(first)
    extra["PrimaryAttribute"] = extra["Payload"]["ID"] = "QO_B"
    group["Payload"]["Quotas"].append("QO_B")
    data["SurveyElements"].append(extra)
    return extra["Payload"]


def segments(numeric=False):
    data = automatic(1, CountQuotas="No")
    elements = data["SurveyElements"]
    flow = next(e["Payload"]["Flow"] for e in elements if e["Element"] == "FL")
    first = elements[-1]["Payload"]
    second = second_counter(data)
    if numeric:
        elements[0]["Payload"] = dict(
            QuestionID="QIDgender", QuestionType="TE", Selector="SL", QuestionText="Age",
            DataExportTag="gender", Validation={"Settings": {
                "Type": "ContentType", "ContentType": "ValidNumber", "ForceResponse": "ON",
            }},
        )
    for i, (key, quota) in enumerate([("one", first), ("two", second)], start=1):
        quota["Logic"]["0"]["0"] = dict(
            Type="Expression", LogicType="EmbeddedField", LeftOperand="segment",
            Operator="EqualTo", RightOperand=key,
        )
        gate = branch("QIDgender", i, [write(i, segment=key)], f"branch_{i}")
        if numeric:
            low, high = (18, 39) if i == 1 else (40, 95)
            tests = gate["BranchLogic"]["0"]
            tests["0"].update(ChoiceLocator="q://QIDgender/ChoiceTextEntryValue",
                              Operator="GreaterThanOrEqual", RightOperand=str(low))
            tests["1"] = dict(tests["0"], Operator="LessThanOrEqual",
                              RightOperand=str(high), Conjunction="And")
        flow.insert(i, gate)
    return data, flow


@pytest.mark.parametrize("numeric,answers", [
    (False, ["Woman", "Man", "Nonbinary"]),
    (True, [39, 40, 96]),
])
def test_quota_checks_use_the_correct_conditional_assignment(numeric, answers):
    data, _ = segments(numeric)
    original = deepcopy(data)
    report = import_qsf(data, allocation_scope="segments")
    assert data == original
    assert {d.feature for d in report.diagnostics} == ({"Validation"} if numeric else set())
    survey = Survey.from_dict(report.survey.to_dict())
    plans = report.quotas
    assert [p["checks"][0]["after"] for p in plans] == ["qsf_segment", "qsf_segment_2"]
    assert all(not p["exit_records"] for p in plans)
    for i, value in enumerate(answers[:2]):
        admitted = run(survey, [(f"open{i}", value, "")])[0].answer
        assert admitted["end"] == "ok" and admitted[plans[i]["question"]] == "counted"
        assert not admitted.get(plans[1-i]["question"])
        full = run(survey, [(f"full{i}", value, "")])[0].answer
        assert full[plans[i]["exit_question"]] == "QuotaMet"
        assert not full.get("end") and all(not full.get(p["question"]) for p in plans)
    other = run(survey, [("other", answers[2], "")])[0].answer
    assert other["end"] == "ok" and all(not other.get(p["question"]) for p in plans)


@pytest.mark.parametrize("case", ["same_choice", "overlap", "or", "duplicate"])
def test_changing_segment_retires_old_match_and_stops_at_first_full_check(case):
    data, flow = segments(case in ("overlap", "or"))
    tests = flow[2]["BranchLogic"]["0"]
    if case == "same_choice":
        tests["0"]["ChoiceLocator"] = "q://QIDgender/SelectableChoice/1"
    elif case == "overlap":
        tests["0"]["RightOperand"] = "39"
    elif case == "or":
        tests["1"]["Conjunction"] = "Or"
    else:
        flow[2]["Flow"][0]["EmbeddedData"][0]["Value"] = "one"
    result = import_qsf(data, allocation_scope=case)
    assert not any(d.feature == "Quota" for d in result.diagnostics)
    survey = Survey.from_dict(result.survey.to_dict())
    first, second = result.quotas
    for plan in result.quotas:
        assert plan["segment_versions"]["segment"] == [c["after"] for c in plan["checks"]]
    value = 39 if case in ("overlap", "or") else "Woman"
    admitted = run(survey, [("first", value, "")])[0].answer
    assert admitted[first["checks"][0]["question"]] == "open"
    assert admitted["end"] == "ok"
    selected, retired = (first, second) if case == "duplicate" else (second, first)
    assert admitted[selected["question"]] == "counted"
    assert not admitted.get(retired["question"])
    repeated = run(survey, [("second", value, "")])[0].answer
    check = selected["checks"][0 if case == "duplicate" else 1]
    assert repeated[check["question"]] == "met" and repeated[check["exit_question"]] == "QuotaMet"
    assert not repeated.get("end") and all(not repeated.get(p["question"]) for p in result.quotas)


def test_unmapped_overwrite_blocks_the_whole_group():
    data, flow = segments()
    flow.append(write("last", segment="three"))
    result = import_qsf(data, allocation_scope="invalid")
    assert any(d.feature == "Quota" for d in result.diagnostics)
    assert not result.survey._state_before_writes


def test_unbound_redirects_preserve_each_uncounted_quota_marker():
    data = automatic(0, CountQuotas="No", SurveyTermination="Redirect",
                     EOSRedirectURL="https://example.org/a?id=${e://Field/id}")
    second = second_counter(data)
    second["EndSurveyOptions"]["EOSRedirectURL"] = "https://example.org/b?id=${e://Field/id}"
    report = import_qsf(data, allocation_scope="redirects")
    assert {d.feature for d in report.diagnostics} == {"EndSurvey"}
    assert all(p["review_redirect"] and not p["exit_records"] for p in report.quotas)
    assert len({p["exit_question"] for p in report.quotas}) == 2
    assert all(not e.get("redirect_url") for e in report.flow_endings)
    result = run(report.survey, [("full", "Woman", "")])[0].answer
    assert all(result[p["checks"][0]["question"]] == "met" for p in report.quotas)
    assert sum(result.get(p["exit_question"]) == "QuotaMet" for p in report.quotas) == 1
    assert not result.get("end") and all(not result.get(p["question"]) for p in report.quotas)


@pytest.mark.parametrize("conflict", [
    {"CountQuotas": "Yes"}, {"IgnoreResponse": "Yes"},
    {"EOSRedirectURL": "https://example.org/active"},
])
def test_cannot_ignore_different_recording_settings_or_a_live_redirect(conflict):
    data = automatic(0, CountQuotas="No", SurveyTermination="Redirect",
                     EOSRedirectURL="https://example.org/a?id=${e://Field/id}")
    second = second_counter(data)
    second["EndSurveyOptions"].update(conflict)
    report = import_qsf(data, allocation_scope="conflict")
    assert any(d.feature == "Quota" for d in report.diagnostics)
    assert not report.survey._state_before_writes


def test_inclusive_duration_gate_uses_attempt_seconds_and_reports_input(tmp_path):
    data, flow = segments()
    gate = branch("QIDgender", 1, [dict(Type="EndSurvey", FlowID="speed_end",
        EndingType="Advanced", Options={"CountQuotas": "No", "ResponseFlag": "Screened",
                                       "SurveyTermination": "DefaultMessage"})], "speed")
    gate["BranchLogic"]["0"]["0"] = dict(
        Type="Expression", LogicType="EmbeddedField", LeftOperand="Q_TotalDuration",
        Operator="LessThanOrEqual", RightOperand="900",
    )
    flow.append(gate)
    report = import_qsf(data, allocation_scope="duration")
    assert not report.diagnostics
    path = tmp_path / "duration.qsf"
    path.write_text(json.dumps(data))
    result = CliRunner().invoke(app, [
        "surveys", "import-qsf", str(path), "--allocation-scope", "duration",
        "--output", str(tmp_path / "duration.ep"),
    ])
    assert result.exit_code == 0, result.output
    field = json.loads(result.output)["data"]["elapsed_seconds_field"]
    assert field == report.humanize_schema["survey"]["elapsed_seconds_field"]
    survey = Survey.from_dict(report.survey.to_dict())
    stop = next(e for e in report.flow_endings if e["flow_id"] == "speed_end")
    rule, = survey.rule_collection.applicable_rules(survey.question_names.index(stop["question"]), before_rule=True)
    for seconds in (899, 900, 901):
        value = survey["qsf_duration"].answer_question_directly({"scenario": {field: seconds}})
        assert rule.evaluate({"qsf_duration.answer": value["answer"]}) == (seconds > 900)


def terminal_codes():
    data = automatic(3, CountQuotas="No")
    manual = second_counter(data)
    manual["QuotaAction"] = "ForBranching"
    manual["Logic"]["0"]["0"] = dict(
        Type="Expression", LogicType="EmbeddedField", LeftOperand="status",
        Operator="EqualTo", RightOperand="done",
    )
    root = next(e["Payload"]["Flow"] for e in data["SurveyElements"] if e["Element"] == "FL")
    for i in (1, 2, 3):
        stop = dict(Type="EndSurvey", FlowID=f"end_{i}", EndingType="Advanced",
                    Options=dict(SurveyTermination="DefaultMessage", CountQuotas="No" if i == 3 else "Yes"))
        root.append(branch("QIDgender", i, [write(i, status="done"), stop], f"arm_{i}"))
    return data, root


def test_passive_counter_uses_only_the_terminal_code_of_the_reached_exit():
    data, _ = terminal_codes()
    report = import_qsf(data, allocation_scope="terminal")
    assert not any(d.feature == "Quota" for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    plan = report.quotas[1]
    assert plan["terminal_matches"] == ["end_1", "end_2"]
    for idx, value in enumerate(("Woman", "Man", "Nonbinary", "Prefer not to answer"), 1):
        result = run(survey, [(str(idx), value, "")])[0].answer
        assert not result.get(plan["question"])
        reached = [x["flow_id"] for x in plan["exit_records"] if result.get(x["question"]) == "counted"]
        assert reached == ([f"end_{idx}"] if idx < 3 else [])


@pytest.mark.parametrize("mutation", ["earlier", "duplicate", "computed"])
def test_ambiguous_terminal_code_never_installs_partial_writes(mutation):
    data, root = terminal_codes()
    if mutation == "earlier":
        root.insert(1, write("other", status="done"))
    elif mutation == "duplicate":
        row = root[-1]["Flow"][0]["EmbeddedData"]
        row.append(deepcopy(row[0]))
    else:
        root[-1]["Flow"][0]["EmbeddedData"][0]["Value"] = "${e://Field/missing}"
    report = import_qsf(data, allocation_scope="ambiguous")
    assert any(d.feature == "Quota" for d in report.diagnostics)
    assert not report.survey._state_before_writes
