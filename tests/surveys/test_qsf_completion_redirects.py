import pytest

from edsl import Survey
from edsl.coop.coop_humanize_schema import validate_humanize_schema
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_stratified_allocation import branch, source

SCREEN = "https://example.org/screen?code=A%2FB&part=1"
FINISH = "https://example.org/complete#done"


def ending(flow_id, url):
    return {"Type": "EndSurvey", "FlowID": flow_id, "EndingType": "Advanced",
            "Options": {"Advanced": "true", "SurveyTermination": "Redirect", "EOSRedirectURL": url}}


def redirect_survey():
    data = source()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    flow.insert(1, branch("QIDgender", 2, [ending("FL_out", SCREEN)], "FL_screen"))
    flow.append(ending("FL_complete", FINISH))
    return data


@pytest.mark.parametrize("group, switch, supported", [
    ({"Public": False, "Quotas": []}, "", True),
    ({"Public": False, "Quotas": ["QO_missing"]}, "", False),
    ({"Public": False}, "", False),
    ({"Public": True, "Quotas": []}, "", False),
    ({"Public": False, "Quotas": []}, "Yes", False),
])
def test_inactive_screen_label_and_empty_private_quota_group(group, switch, supported):
    data = redirect_survey()
    options = data["SurveyElements"][-1]["Payload"]["Flow"][1]["Flow"][0]["Options"]
    options.update(CountQuotas="No", Screenout=switch, ScreenOutName="Old label")
    data["SurveyElements"].append({"Element": "QG", "PrimaryAttribute": "QG_test", "Payload": group})
    report = import_qsf(data, allocation_scope="study")
    assert any(e["flow_id"] == "FL_out" for e in report.flow_endings) is supported
    assert any(d.feature == "EndSurvey" for d in report.diagnostics) is not supported


def test_both_redirects_survive_import_and_reload(tmp_path):
    report = import_qsf(redirect_survey(), allocation_scope="study")
    path = tmp_path / "study.ep"
    report.survey.git.save(path)
    survey = Survey.git.load(path, sync_coop=False)
    validate_humanize_schema(survey, report.humanize_schema)
    markers = {e["flow_id"]: e["question"] for e in report.flow_endings}
    assert report.humanize_schema["survey"]["completion_redirects"] == {
        "by_question": {markers["FL_out"]: SCREEN, markers["FL_complete"]: FINISH}
    }
    assert all(survey[name].answer_question_directly({})["answer"] == "end" for name in markers.values())


def test_standard_screen_overrides_global_redirect():
    data = redirect_survey()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    flow[-1]["Options"] = {"Advanced": "true", "SurveyTermination": "DefaultMessage"}
    data["SurveyElements"].append({"Element": "SO", "Payload": {"SurveyTermination": "Redirect", "EOSRedirectURL": FINISH}})
    report = import_qsf(data, allocation_scope="study")
    config = report.humanize_schema["survey"]["completion_redirects"]
    assert config["default_url"] == FINISH and set(config["by_question"].values()) == {None, SCREEN}


@pytest.mark.parametrize("value", ["", "http://example.org", "https://example.org/\u000afoo",
                                   "https://example.org/${e://Field/code}", "https://user@example.org",
                                   "/complete", "https://example.org\\hi", "javascript:void(0)"])
def test_unsupported_flow_destination_remains_in_review(value):
    data = redirect_survey()
    data["SurveyElements"][-1]["Payload"]["Flow"][-1]["Options"]["EOSRedirectURL"] = value
    report = import_qsf(data, allocation_scope="study")
    assert any(d.feature == "EndSurvey" and d.source_id == "FL_complete" for d in report.diagnostics)


def test_custom_survey_default_is_reviewed_only_if_a_path_inherits_it():
    data = redirect_survey()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    data["SurveyElements"].append({"Element": "SO", "Payload": {"SurveyTermination": "DisplayMessage"}})
    report = import_qsf(data, allocation_scope="study")
    assert not any(d.feature == "SurveyCompletion" for d in report.diagnostics)
    flow.pop()
    report = import_qsf(data, allocation_scope="study")
    assert any(d.feature == "SurveyCompletion" for d in report.diagnostics)



@pytest.mark.parametrize(("ending_type", "mode", "inherits"), [
    ("Default", "Redirect", True),
    ("Default", "DisplayMessage", True),
    ("Default", "DefaultMessage", True),
    ("Advanced", "DefaultMessage", False),
])
def test_selected_end_mode_with_retained_editor_values(tmp_path, ending_type, mode, inherits):
    from copy import deepcopy
    from edsl.surveys import EndOfSurvey
    from tests.surveys.test_qsf_stratified_allocation import run

    data = redirect_survey()
    early = data["SurveyElements"][-1]["Payload"]["Flow"][1]["Flow"][0]
    early.update(EndingType=ending_type, Options={
        "SurveyTermination": mode, "Advanced": "" if inherits else "true",
        "EOSRedirectURL": SCREEN, "EOSMessage": "MS_cached", "EOSMessageLibrary": "UR_cached",
    })
    data["SurveyElements"].append({
        "Element": "SO", "Payload": {"SurveyTermination": "Redirect", "EOSRedirectURL": FINISH}
    })
    original = deepcopy(data)
    report = import_qsf(data, allocation_scope="test_ending")
    assert original == data
    assert not any(d.feature == "EndSurvey" for d in report.diagnostics)
    early, last = report.flow_endings
    by_question = report.humanize_schema["survey"]["completion_redirects"]["by_question"]
    if inherits:
        assert early["question"] not in by_question
    else:
        assert by_question[early["question"]] is None
    assert by_question[last["question"]] == FINISH
    path = tmp_path / "end.ep"
    report.survey.git.save(path)
    survey = Survey.git.load(path, sync_coop=False)
    validate_humanize_schema(survey, report.humanize_schema)
    assert survey.next_question(early["question"], {early["question"] + ".answer": "end"}) == EndOfSurvey
    excluded, admitted = run(survey, [("excluded", "Man", ""), ("admitted", "Woman", "")])
    assert excluded.answer[early["question"]] == "end" and not excluded.answer.get("end")
    assert not admitted.answer.get(early["question"]) and admitted.answer["end"] == "ok"


def test_inherited_custom_survey_setting_keeps_its_own_finding():
    data = redirect_survey()
    data["SurveyElements"][-1]["Payload"]["Flow"][-1].update(
        EndingType="Default", Options={"Advanced": "", "SurveyTermination": "Redirect", "EOSRedirectURL": SCREEN}
    )
    data["SurveyElements"].append({"Element": "SO", "Payload": {
        "SurveyTermination": "DisplayMessage", "EOSMessage": "MS_active",
    }})
    report = import_qsf(data, allocation_scope="study")
    assert any(d.feature == "SurveyCompletion" for d in report.diagnostics)
    assert not any(d.feature == "EndSurvey" for d in report.diagnostics)


@pytest.mark.parametrize("destination", [
    "http://example.org/screen", "https://example.org/${e://Field/code}",
    "javascript:void(0)",
])
@pytest.mark.parametrize("inherit", [False, True])
def test_screening_stop_is_independent_of_destination(destination, inherit):
    from tests.surveys.test_qsf_stratified_allocation import run

    data = redirect_survey()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    flow[1]["Flow"][0]["Options"]["EOSRedirectURL"] = destination
    if inherit:
        data["SurveyElements"].append({
            "Element": "SO",
            "Payload": {"SurveyTermination": "Redirect", "EOSRedirectURL": FINISH},
        })
    report = import_qsf(data, allocation_scope="study")
    assert any(d.feature == "EndSurvey" and d.source_id == "FL_out" for d in report.diagnostics)
    early, last = report.flow_endings
    config = report.humanize_schema["survey"]["completion_redirects"]
    expected = {last["question"]: FINISH}
    if inherit:
        expected[early["question"]] = None
        assert config["default_url"] == FINISH
    assert config["by_question"] == expected
    assert destination not in str(report.humanize_schema)
    survey = Survey.from_dict(report.survey.to_dict())
    validate_humanize_schema(survey, report.humanize_schema)
    denied, admitted = run(survey, [("out", "Man", ""), ("in", "Woman", "")])
    assert denied.answer[early["question"]] == "end" and not denied.answer.get("end")
    assert not admitted.answer.get(early["question"]) and admitted.answer["end"] == "ok"


@pytest.mark.parametrize("extra", [
    {"CountQuotas": "No"}, {"DoNotRecord": "true"}, {"ResponseFlag": "ScreenedOut"},
    {"EOSRedirectURL": ""}, {"Advanced": "false"},
])
def test_deferred_redirect_cannot_mask_response_actions_or_ambiguous_settings(extra):
    data = redirect_survey()
    options = data["SurveyElements"][-1]["Payload"]["Flow"][1]["Flow"][0]["Options"]
    options.update(EOSRedirectURL="http://example.org/out")
    options.update(extra)
    if "CountQuotas" in extra:
        data["SurveyElements"].append({"Element": "QO", "PrimaryAttribute": "QO_one", "Payload": {}})
    report = import_qsf(data, allocation_scope="study")
    assert all(e["flow_id"] != "FL_out" for e in report.flow_endings)
    assert any(d.feature == "EndSurvey" and d.source_id == "FL_out" for d in report.diagnostics)


@pytest.mark.parametrize("flag", ["Screened", "QuotaMet"])
def test_flag_only_on_reached_exit_after_reload(tmp_path, flag):
    from copy import deepcopy
    from tests.surveys.test_qsf_stratified_allocation import run

    data = redirect_survey()
    options = data["SurveyElements"][-1]["Payload"]["Flow"][1]["Flow"][0]["Options"]
    options.update(ResponseFlag=flag, CountQuotas="No", AnonymizeResponse="",
                   ResponseSummary="", EmailThankYou="", IgnoreResponse="No")
    original = deepcopy(data)
    report = import_qsf(data, allocation_scope="flags")
    assert data == original
    assert not any(d.feature == "EndSurvey" for d in report.diagnostics)
    early, last = report.flow_endings
    assert early["response_flag"] == flag and "response_flag" not in last
    path = tmp_path / "flagged.ep"
    report.survey.git.save(path)
    survey = Survey.git.load(path, sync_coop=False)
    validate_humanize_schema(survey, report.humanize_schema)
    denied, admitted = run(survey, [("excluded", "Man", ""), ("admitted", "Woman", "")])
    assert denied.answer[early["question"]] == flag
    assert not denied.answer.get("end") and not denied.answer.get(last["question"])
    assert not admitted.answer.get(early["question"])
    assert admitted.answer[last["question"]] == "end"


@pytest.mark.parametrize("extra", [
    {"AnonymizeResponse": "Yes"}, {"IgnoreResponse": "Yes"}, {"EmailThankYou": "Yes"},
    {"ResponseSummary": "Yes"}, {"CountQuotas": "unknown"}, {"Other": ""},
])
def test_flag_cannot_mask_unsupported_actions(extra):
    data = redirect_survey()
    options = data["SurveyElements"][-1]["Payload"]["Flow"][1]["Flow"][0]["Options"]
    options.update(ResponseFlag="Screened", **extra)
    report = import_qsf(data, allocation_scope="flags")
    assert all(e["flow_id"] != "FL_out" for e in report.flow_endings)
    assert any(d.feature == "EndSurvey" and d.source_id == "FL_out" for d in report.diagnostics)


def test_final_flag_is_retained_without_a_redirect():
    data = redirect_survey()
    data["SurveyElements"][-1]["Payload"]["Flow"][-1]["Options"] = {
        "SurveyTermination": "DefaultMessage", "ResponseFlag": "Screened",
    }
    report = import_qsf(data, allocation_scope="flags")
    last = report.flow_endings[-1]
    assert last["flow_id"] == "FL_complete"
    assert report.survey[last["question"]].answer_question_directly({})["answer"] == "Screened"


@pytest.mark.parametrize("default", ["DefaultMessage", "Redirect", "DisplayMessage"])
def test_absent_mode_preserves_stop_and_suppresses_ambiguous_redirect(default):
    data = redirect_survey()
    data["SurveyElements"][-1]["Payload"]["Flow"][1]["Flow"][0]["Options"] = {"Advanced": "true"}
    data["SurveyElements"].append({"Element": "SO", "Payload": {
        "SurveyTermination": default, "EOSRedirectURL": FINISH,
    }})
    report = import_qsf(data, allocation_scope="flags")
    exits = [e for e in report.flow_endings if e["flow_id"] == "FL_out"]
    assert bool(exits) == (default != "DisplayMessage")
    if default == "Redirect":
        exit_step, = exits
        name = exit_step["question"]
        assert exit_step["review_redirect"] and exit_step["redirect_url"] is None
        redirects = report.humanize_schema["survey"]["completion_redirects"]
        assert redirects["default_url"] == FINISH
        assert redirects["by_question"][name] is None
        validate_humanize_schema(report.survey, report.humanize_schema)
        assert any(d.source_id == "FL_out" and d.feature == "EndSurvey" for d in report.diagnostics)
        from edsl.surveys.base import EndOfSurvey
        survey = Survey.from_dict(report.survey.to_dict())
        assert survey.next_question(name, {name + ".answer": "end"}) == EndOfSurvey


@pytest.mark.parametrize("confirm, enabled", [(None, True), ("No", True), ("Yes", False)])
def test_printable_response_summary_only_after_submission(confirm, enabled):
    from tests.surveys.test_qsf_native_randomization import instrument

    data = instrument([["choice"]])
    options = {"SurveyTermination": "ResponseSummary", "ResponseSummary": "Yes"}
    if confirm:
        options["ConfirmResponseSummary"] = confirm
    data["SurveyElements"].append({"Element": "SO", "Payload": options})
    result = import_qsf(data)
    assert result.humanize_schema.get("survey", {}).get("show_response_summary", False) is enabled
    assert any(d.feature == "SurveyCompletion" for d in result.diagnostics) != enabled
    validate_humanize_schema(result.survey, result.humanize_schema)


def test_response_summary_cli_and_import_report(tmp_path):
    import json
    from click.testing import CliRunner
    from edsl.__main__ import app
    from tests.test_cli_qsf import invoke
    from tests.surveys.test_qsf_native_randomization import instrument

    data = instrument([["choice"]])
    options = {"SurveyTermination": "ResponseSummary", "ResponseSummary": "Yes"}
    data["SurveyElements"].append({"Element": "SO", "Payload": options})
    path = tmp_path / "receipt.qsf"
    path.write_text(json.dumps(data))
    destination = tmp_path / "study.ep"
    result, payload = invoke(path, destination)
    assert result.exit_code == 0, result.output
    assert payload["data"]["show_response_summary"] is True
    config = tmp_path / "receipt.json"
    base = ["humanize", "schema", "create", "--survey", str(destination)]
    runner = CliRunner()
    enabled = runner.invoke(app, base + ["--show-response-summary", "--output", str(config)])
    assert enabled.exit_code == 0, enabled.output
    assert json.loads(config.read_text())["survey"]["show_response_summary"] is True
    off = runner.invoke(app, base + ["--no-response-summary", "--base-schema", str(config)])
    assert off.exit_code == 0, off.output
    assert json.loads(off.output)["data"]["schema"]["survey"]["show_response_summary"] is False
