"""Entry closure is a survey-wide decision made before any questions."""

import pytest

from edsl import Survey
from edsl.coop.coop_humanize_schema import validate_humanize_schema
from edsl.coop.exceptions import HumanizeSchemaValidationError
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_direct_quotas import automatic
from tests.surveys.test_qsf_stratified_allocation import branch, run


def source(limit=1, message=False):
    data = automatic(limit)
    quota = data["SurveyElements"][-1]["Payload"]
    quota["QuotaAction"] = "DontDisplaySurvey"
    info = dict(
        Type="Expression", LogicType="QuotaAction", ActionType="DontDisplaySurvey"
    )
    if message:
        info.update(
            ShowInactiveMessage=1, InactiveMessageLibrary="lib", InactiveMessage="msg"
        )
    quota["ActionInfo"] = {"Type": "BooleanExpression", "0": {"Type": "If", "0": info}}
    return data


def test_entry_blocks_all_groups_only_after_matching_finish(tmp_path):
    report = import_qsf(
        source(message=True),
        allocation_scope="entry",
        completion_messages={"lib": {"msg": "No more places."}},
    )
    assert not report.diagnostics
    (plan,) = report.quotas
    gate = plan["checks"][0]["question"]
    assert report.humanize_schema["survey"]["entry_quota"] == {
        "question": gate,
        "closed_text": "No more places.",
    }
    path = tmp_path / "entry.ep"
    report.survey.git.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    validate_humanize_schema(survey, report.humanize_schema)

    def finish(i, group):
        return run(survey, [(str(i), group, "")])[0].answer

    assert finish(1, "Man")["end"] == "ok"
    assert finish(2, "Woman")[plan["question"]] == "counted"
    for rid, group in [(3, "Man"), (4, "Woman")]:
        blocked = finish(rid, group)
        assert blocked[gate] == "met"
        assert not blocked.get("gender") and not blocked.get(plan["question"])


def test_zero_limit_and_missing_library():
    report = import_qsf(source(0, message=True), allocation_scope="zero")
    assert [d.feature for d in report.diagnostics] == ["QuotaMessage"]
    assert not run(report.survey, [("one", "Woman", "")])[0].answer.get("gender")
    schema = report.humanize_schema
    schema["survey"]["entry_quota"]["question"] = "gender"
    with pytest.raises(HumanizeSchemaValidationError):
        validate_humanize_schema(report.survey, schema)


@pytest.mark.parametrize("count", ["Yes", "No"])
def test_early_exit_only_counts_when_enabled(count):
    data = source()
    flow = next(e for e in data["SurveyElements"] if e["Element"] == "FL")["Payload"][
        "Flow"
    ]
    early = dict(
        FlowID="FL_early",
        Type="EndSurvey",
        EndingType="Advanced",
        Options=dict(CountQuotas=count, SurveyTermination="DefaultMessage"),
    )
    flow.insert(1, branch("QIDgender", 1, [early], "FL_b"))
    result = import_qsf(data, allocation_scope="early")
    assert not result.diagnostics
    (plan,) = result.quotas
    assert len(plan["exit_records"]) == int(count == "Yes")
    first = run(result.survey, [("1", "Woman", "")])[0].answer
    assert not first.get("end") and not first.get(plan["question"])
    second = run(result.survey, [("2", "Man", "")])[0].answer
    assert (second.get("end") == "ok") == (count == "No")


@pytest.mark.parametrize(
    "change", [{"OverQuotaAction": "Delete"}, {"ActionElement": "other"}]
)
def test_unsupported_quota_has_no_writes(change):
    data = source()
    data["SurveyElements"][-1]["Payload"].update(change)
    result = import_qsf(data, allocation_scope="review")
    assert any(d.feature == "Quota" for d in result.diagnostics)
    assert not result.survey._state_before_writes


def test_cli_entry_guide_rehearses_all_shop_groups(tmp_path, monkeypatch):
    import json
    import runpy
    from click.testing import CliRunner
    from edsl.__main__ import app

    monkeypatch.chdir(tmp_path)
    runner = CliRunner()

    def invoke(*args):
        reply = runner.invoke(app, args)
        assert reply.exit_code == 0, reply.output
        return json.loads(reply.output)["data"]

    (tmp_path / "input.qsf").write_text(json.dumps(source(message=True)))
    (tmp_path / "text.json").write_text(json.dumps({"lib": {"msg": "Full."}}))
    result = invoke(
        "surveys",
        "import-qsf",
        "input.qsf",
        "--output",
        "draft.ep",
        "--allocation-scope",
        "test",
        "--completion-messages",
        "text.json",
        "--strict",
    )
    gate = result["completion_quotas"][0]["checks"][0]["question"]
    assert result["entry_quota"] == {"question": gate, "has_closed_text": True}
    guide = invoke(*result["quota_guide"].split()[1:], "--json")["files"][0]["content"]
    code = guide.split("## Close a survey")[1].split("```python\n")[1].split("```")[0]
    (tmp_path / "example.py").write_text(code)
    runpy.run_path("example.py")
    assert invoke("surveys", "show", "wave.ep")["completion_quotas"][0]["limit"] == 1


def test_displayed_question_only_counts_after_its_page():
    data = source()
    flow = next(e for e in data["SurveyElements"] if e["Element"] == "FL")["Payload"][
        "Flow"
    ]
    exit_node = dict(
        Type="EndSurvey",
        EndingType="Advanced",
        FlowID="FL_finish",
        Options=dict(SurveyTermination="DefaultMessage"),
    )
    flow.insert(1, branch("QIDgender", 1, [exit_node], "FL_branch"))
    test = data["SurveyElements"][-1]["Payload"]["Logic"]["0"]["0"]
    test.update(
        QuestionID="QIDend",
        ChoiceLocator="q://QIDend/DisplayableQuestion/1",
        LeftOperand="q://QIDend/QuestionDisplayed",
        Operator="Displayed",
        QuestionIDFromLocator="QIDend",
    )
    result = import_qsf(data, allocation_scope="view")
    assert not result.diagnostics
    (plan,) = result.quotas
    assert not plan["exit_records"]
    assert not run(result.survey, [("1", "Woman", "")])[0].answer.get("end")
    assert (
        run(result.survey, [("2", "Man", "")])[0].answer[plan["question"]] == "counted"
    )
    assert not run(result.survey, [("3", "Man", "")])[0].answer.get("gender")


def mixed_entry_source():
    from copy import deepcopy

    data = source(limit=2)
    group, entry = data["SurveyElements"][-2:]
    passive = deepcopy(entry)
    passive["PrimaryAttribute"] = passive["Payload"]["ID"] = "QO_B"
    passive["Payload"].update(QuotaAction="ForBranching", Occurrences=1)
    passive["Payload"]["ActionInfo"]["0"]["0"]["ActionType"] = "ForBranching"
    group["Payload"]["Quotas"].insert(0, "QO_B")
    data["SurveyElements"].insert(-1, passive)
    return data


def test_only_entry_counter_closes_the_survey(tmp_path):
    report = import_qsf(mixed_entry_source(), allocation_scope="mixed_entry")
    assert not report.diagnostics
    passive, entry = report.quotas
    assert passive["record_only"] and passive["checks"] == []
    gate = entry["checks"][0]["question"]
    assert report.humanize_schema["survey"]["entry_quota"]["question"] == gate
    path = tmp_path / "mixed.ep"
    report.survey.git.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    validate_humanize_schema(survey, report.humanize_schema)

    def visit(rid, gender):
        return run(survey, [(rid, gender, "")])[0].answer

    first = visit("a", "Woman")
    assert first[passive["question"]] == first[entry["question"]] == "counted"
    other = visit("b", "Man")
    assert other["end"] == "ok" and not other.get(passive["question"])
    assert visit("c", "Woman")[entry["question"]] == "counted"
    assert visit("d", "Man")[gate] == "met"


@pytest.mark.parametrize("fault", ["two_gates", "unknown_condition", "invalid_action"])
def test_incomplete_entry_group_has_no_final_writes(fault):
    data = mixed_entry_source()
    passive = data["SurveyElements"][-2]["Payload"]
    if fault == "two_gates":
        passive["QuotaAction"] = "DontDisplaySurvey"
        passive["ActionInfo"]["0"]["0"]["ActionType"] = "DontDisplaySurvey"
    elif fault == "invalid_action":
        passive["OverQuotaAction"] = "Delete"
    else:
        passive["Logic"]["0"]["0"]["Operator"] = "Unknown"
    report = import_qsf(data, allocation_scope="broken")
    assert any(d.feature == "Quota" for d in report.diagnostics)
    assert not report.survey._state_before_writes


@pytest.mark.parametrize("join", ["And", "Or"])
def test_early_stop_requires_a_mandatory_late_input(join):
    data = mixed_entry_source()
    steps = next(e["Payload"]["Flow"] for e in data["SurveyElements"] if e["Element"] == "FL")
    stop = dict(Type="EndSurvey", FlowID="FL_stop", EndingType="Advanced",
                Options={"SurveyTermination": "DefaultMessage"})
    steps.insert(1, branch("QIDgender", 1, [stop], "FL_leave"))
    steps.append(dict(Type="EmbeddedData", FlowID="FL_completed", EmbeddedData=[
        dict(Type="Custom", Field="completed", Value="yes", VariableType="String"),
    ]))
    for item in data["SurveyElements"][-2:]:
        item["Payload"]["Logic"]["0"]["1"] = dict(
            Type="Expression", LogicType="EmbeddedField", LeftOperand="completed",
            RightOperand="yes", Operator="EqualTo", Conjunction=join,
        )
    report = import_qsf(data, allocation_scope="late")
    if join == "And":
        assert not any(d.feature == "Quota" for d in report.diagnostics)
        for plan in report.quotas:
            assert plan["nonmatching_endings"] == ["FL_stop"]
            assert not plan["exit_records"]
    else:
        assert all(not p.get("nonmatching_endings") for p in report.quotas)


def contact_exit(explicit=True):
    data = source(2)
    blocks = next(e["Payload"] for e in data["SurveyElements"] if e["Element"] == "BL")
    blocks[0]["BlockElements"][0]["SkipLogic"] = [dict(
        SkipLogicID=1, Condition="Selected", SkipToDestination="ENDOFSURVEY",
        ChoiceLocator="q://QIDgender/SelectableChoice/1",
    )]
    if explicit:
        flow = next(e["Payload"]["Flow"] for e in data["SurveyElements"] if e["Element"] == "FL")
        flow.append(dict(
            Type="EndSurvey", FlowID="final", EndingType="Advanced",
            Options=dict(SurveyTermination="Redirect", EOSRedirectURL="https://example.org/done"),
        ))
    data["SurveyElements"][-1]["Payload"]["Logic"]["0"]["0"] = dict(
        Type="Expression", LogicType="EmbeddedField", LeftOperand="eligible",
        Operator="EqualTo", RightOperand="0",
    )
    return data


@pytest.mark.parametrize("explicit", [True, False])
def test_contact_quota_counts_once_on_both_paths(tmp_path, explicit):
    from edsl import Agent, Model, Scenario
    from tests.surveys.test_qsf_stratified_allocation import answer

    report = import_qsf(contact_exit(explicit), allocation_scope="contacts")
    assert [d.feature for d in report.diagnostics] == ["EmbeddedData"]
    plan, = report.quotas
    assert plan["contact_inputs"] == {"eligible": "qsf_eligible"}
    jump = plan["question_exit_record"]
    assert report.skips[0]["destination"] == jump
    assert (jump != plan["question"]) == explicit
    path = tmp_path / "entry.ep"
    report.survey.git.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    validate_humanize_schema(survey, report.humanize_schema)

    def visit(rid, gender, **columns):
        person = Agent(traits=dict(respondent_id=rid, scripted_gender=gender, scripted_age=""))
        person.add_direct_question_answering_method(answer)
        return survey.by(Scenario(columns)).by(person).by(Model("test")).run(
            cache=False, disable_remote_inference=True, disable_remote_cache=True,
            progress_bar=False, stop_on_exceptions=True,
        )[0].answer

    for omitted in [visit("a", "Woman"), visit("b", "Man", eligible="1")]:
        assert not omitted.get(jump) and not omitted.get(plan["question"])
    first = visit("c", "Woman", eligible="0")
    assert first[jump] == "counted" and not first.get("end")
    second = visit("d", "Man", eligible="0")
    assert second[plan["question"]] == "counted" and second["end"] == "ok"
    if explicit:
        marker = report.flow_endings[0]["question"]
        assert not first.get(marker) and not first.get(plan["question"])
        assert second[marker] == "end" and not second.get(jump)
    closed = visit("e", "Man")
    assert closed[plan["checks"][0]["question"]] == "met" and not closed.get("gender")


@pytest.mark.parametrize("fault", ["blank", "reserved", "negative", "later_write", "answer"])
def test_skip_requires_immutable_positive_contact_match(fault):
    data = contact_exit()
    term = data["SurveyElements"][-1]["Payload"]["Logic"]["0"]["0"]
    if fault == "blank":
        term["RightOperand"] = ""
    elif fault == "reserved":
        term["LeftOperand"] = "Q_Reserved"
    elif fault == "negative":
        term["Operator"] = "NotEqualTo"
    elif fault == "later_write":
        flow = next(e["Payload"]["Flow"] for e in data["SurveyElements"] if e["Element"] == "FL")
        flow.insert(1, dict(Type="EmbeddedData", FlowID="FL_write", EmbeddedData=[
            dict(Type="Custom", Field="eligible", Value="0", VariableType="String")
        ]))
    else:
        data["SurveyElements"][-1]["Payload"]["Logic"] = source()["SurveyElements"][-1]["Payload"]["Logic"]
    report = import_qsf(data, allocation_scope="unsafe")
    assert any(d.feature == "Quota" for d in report.diagnostics)
    assert not report.survey._state_before_writes
