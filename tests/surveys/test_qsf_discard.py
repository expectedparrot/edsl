"""Preserve an explicit decision to drop the human submission at an exit."""

import pytest

from edsl import QuestionCompute, QuestionFreeText, Survey
from edsl.coop.coop_humanize_schema import validate_humanize_schema
from edsl.coop.exceptions import HumanizeSchemaValidationError
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_direct_quotas import automatic
from tests.surveys.test_qsf_stratified_allocation import branch, run


def screening():
    data = automatic(1, CountQuotas="No", IgnoreResponse="Yes", AnonymizeResponse="Yes")
    root = next(e["Payload"] for e in data["SurveyElements"] if e["Element"] == "FL")
    quota = data["SurveyElements"][-1]["Payload"]
    quota["Logic"]["0"]["0"] = dict(Type="Expression", LogicType="EmbeddedField",
                                   LeftOperand="code", Operator="EqualTo", RightOperand="1")

    def write(name, value):
        return dict(Type="EmbeddedData", FlowID=name, EmbeddedData=[
            dict(Field="code", Type="Custom", Value=value),
        ])

    exit_node = dict(Type="EndSurvey", FlowID="early", EndingType="Advanced", Options={
        "SurveyTermination": "DefaultMessage", "IgnoreResponse": "Yes",
        "ResponseFlag": "Screened", "CountQuotas": "No",
    })
    root["Flow"][1:1] = [
        branch("QIDgender", 1, [write("fail", "2"), exit_node], "screen"),
        write("pass", "1"),
    ]
    return data, root


def test_excluded_screen_and_full_quota_discard_without_counting(tmp_path):
    data, _ = screening()
    report = import_qsf(data, allocation_scope="demo")
    assert not report.diagnostics
    path = tmp_path / "study.ep"
    report.survey.git.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    validate_humanize_schema(survey, report.humanize_schema)
    quota, = report.quotas
    assert quota["checks"][0]["after"] == "qsf_code_2"
    assert quota["exit_records"] == []
    assert quota["excluded_endings"] == ["early"]
    screen, full = report.humanize_schema["survey"]["discard_on_exit"]
    assert full == quota["exit_question"]
    answers = [run(survey, [(str(i), gender, "")])[0].answer
               for i, gender in enumerate(["Woman", "Man", "Man"])]
    assert answers[0][screen] == "Screened" and not answers[0].get(full)
    assert answers[1][quota["question"]] == "counted" and answers[1]["end"] == "ok"
    assert answers[2][full] == "QuotaMet"
    for answer in [answers[0], answers[2]]:
        assert not answer.get("end") and not answer.get(quota["question"])


@pytest.mark.parametrize("case", ["prior_match", "no_exit", "counted_exit"])
def test_previous_write_cannot_be_ignored_when_it_might_count(case):
    data, root = screening()
    earlier = root["Flow"][1]["Flow"]
    if case == "prior_match":
        earlier[0]["EmbeddedData"][0]["Value"] = "1"
    if case == "no_exit":
        earlier.pop()
    if case == "counted_exit":
        earlier[1]["Options"] = {"CountQuotas": "Yes", "SurveyTermination": "DefaultMessage"}
    result = import_qsf(data, allocation_scope="demo")
    assert any(d.feature == "Quota" for d in result.diagnostics)
    assert not result.survey._state_before_writes


@pytest.mark.parametrize("options", [
    {"CountQuotas": "Yes", "IgnoreResponse": "Yes"},
    {"AnonymizeResponse": "Yes", "CountQuotas": "No"},
    {"IgnoreResponse": "Yes", "CountQuotas": "No", "ResponseSummary": "Yes"},
    {"IgnoreResponse": "Yes", "CountQuotas": "No", "AnonymizeResponse": "No"},
])
def test_conflicting_or_distinct_exit_effects_stay_in_review(options):
    result = import_qsf(automatic(**options), allocation_scope="review")
    assert any(d.feature == "Quota" for d in result.diagnostics)
    assert not (result.humanize_schema or {}).get("survey", {}).get("discard_on_exit")


@pytest.mark.parametrize("case", ["input", "missing", "dynamic", "message", "no_stop", "duplicate", "group"])
def test_discard_requires_a_literal_standalone_server_stop(case):
    survey = Survey([
        QuestionFreeText(question_name="entry", question_text="Enter"),
        QuestionCompute(question_name="stop_here", result_type="text",
                        question_text="{{ entry.answer }}" if case == "dynamic" else "Screened"),
    ])
    if case != "no_stop":
        survey.add_stop_rule("stop_here", "{{ stop_here.answer }} == 'Screened'")
    if case == "group":
        survey.add_question_group("entry", "stop_here", "combined")
    settings = {"discard_on_exit": [{"input": "entry", "missing": "missing"}.get(case, "stop_here")]}
    if case == "duplicate":
        settings["discard_on_exit"].append("stop_here")
    if case == "message":
        settings["completion_messages"] = {"default_text": "Thank you"}
    with pytest.raises(HumanizeSchemaValidationError):
        validate_humanize_schema(survey, {"survey": settings})


def test_branch_quota_drops_only_the_full_segment():
    from tests.surveys.test_qsf_quotas import quota_survey

    data = quota_survey()
    root = next(e["Payload"] for e in data["SurveyElements"] if e["Element"] == "FL")
    root["Flow"][1]["Flow"][0]["Options"]["IgnoreResponse"] = "Yes"
    report = import_qsf(data, allocation_scope="branch")
    assert not report.diagnostics
    marker, = report.humanize_schema["survey"]["discard_on_exit"]
    plan, = report.quotas
    first, full = [run(report.survey, [(i, "Woman", "")])[0].answer for i in ("1", "2")]
    assert first[plan["question"]] == "counted" and not first.get(marker)
    assert full[marker] == "QuotaMet" and not full.get(plan["question"])


@pytest.mark.parametrize("crosses_check", [True, False])
def test_jump_to_block_boundary_cannot_bypass_required_quota_check(crosses_check):
    data = automatic(1, CountQuotas="No", IgnoreResponse="Yes")
    blocks = next(e["Payload"] for e in data["SurveyElements"] if e["Element"] == "BL")
    items = blocks[0]["BlockElements"]
    items[0]["SkipLogic"] = [dict(
        SkipLogicID=1, Condition="Selected", ChoiceLocator="q://QIDgender/SelectableChoice/1",
        SkipToDestination="ENDOFBLOCK",
    )]
    if crosses_check:
        items.extend([{"Type": "Page Break"}, *blocks[1]["BlockElements"]])
        blocks[1]["BlockElements"] = []
    result = import_qsf(data, allocation_scope="boundary")
    assert not result.diagnostics
    quota, = result.quotas
    if crosses_check:
        assert result.skips[0]["after_check"]
    else:
        assert result.skips[0]["destination"] == quota["checks"][0]["question"]
    first, full = [run(result.survey, [(i, "Woman", "")])[0].answer for i in ("1", "2")]
    assert first[quota["question"]] == "counted" and not first.get("control")
    assert full[quota["exit_question"]] == "QuotaMet"
    assert quota["exit_question"] in result.humanize_schema["survey"]["discard_on_exit"]
    assert not full.get(quota["question"]) and not full.get("end")


def test_discard_can_show_static_marker_text_without_recording_a_completion():
    data, root = screening()
    early = root["Flow"][1]["Flow"][-1]
    early["Options"].update(SurveyTermination="DisplayMessage", EOSMessage="MS_notice",
                            EOSMessageLibrary="UR_study")
    report = import_qsf(data, allocation_scope="discard",
                        completion_messages={"UR_study": {"MS_notice": "Not eligible."}})
    assert not report.diagnostics
    schema = report.humanize_schema
    validate_humanize_schema(report.survey, schema)
    settings = schema["survey"]
    screen, full = settings["discard_on_exit"]
    assert settings["completion_messages"]["by_question"] == {screen: "Not eligible."}
    quota, = report.quotas
    assert quota["excluded_endings"] == ["early"]
    answer = run(report.survey, [("1", "Woman", "")])[0].answer
    assert answer[screen] == "Screened" and not answer.get(full) and not answer.get(quota["question"])
