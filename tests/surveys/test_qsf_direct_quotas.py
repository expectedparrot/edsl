"""Automatic EndCurrentSurvey checks must work without a Survey Flow branch."""

from copy import deepcopy

import pytest

from edsl import Survey
from edsl.coop.coop_humanize_schema import validate_humanize_schema
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_quotas import quota_survey
from tests.surveys.test_qsf_stratified_allocation import run


def automatic(limit=1, **options):
    data = quota_survey(limit)
    root = next(e["Payload"] for e in data["SurveyElements"] if e["Element"] == "FL")
    root["Flow"].pop(1)
    counter = data["SurveyElements"][-1]["Payload"]
    counter["QuotaAction"] = "EndCurrentSurvey"
    if options:
        counter["EndSurveyOptions"] = options
    return data


@pytest.mark.parametrize("count", [None, "No", "Yes"])
def test_automatic_stop_after_screen(tmp_path, count):
    data = automatic(**({"CountQuotas": count} if count else {}))
    original = deepcopy(data)
    result = import_qsf(data, allocation_scope="automatic")
    assert original == data
    assert not result.diagnostics
    (plan,) = result.quotas
    assert plan["action"] == "EndCurrentSurvey"
    assert plan["checks"][0]["after"] == "gender"
    path = tmp_path / "screen.ep"
    result.survey.git.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    validate_humanize_schema(survey, result.humanize_schema)

    def respond(rid, group):
        return run(survey, [(rid, group, "")])[0].answer

    first = respond("1", "Woman")
    assert first["end"] == "ok" and first[plan["question"]] == "counted"
    full = respond("2", "Woman")
    assert full[plan["exit_question"]] == "QuotaMet"
    assert full.get("end") is None and full.get(plan["question"]) is None
    if count == "No":
        assert not plan["exit_records"]
    else:
        assert full[plan["exit_records"][0]["question"]] == "counted"
    other = respond("3", "Man")
    assert other["end"] == "ok" and other.get(plan["question"]) is None
    assert not other.get(plan["exit_question"])


def test_unsupported_exit_does_not_write():
    report = import_qsf(automatic(IgnoreResponse="Yes"), allocation_scope="direct")
    assert any(d.feature == "Quota" for d in report.diagnostics)
    assert not report.survey._state_before_writes


def test_no_scope_and_inactive_definitions():
    data = automatic()
    report = import_qsf(data)
    assert any(d.feature == "Quota" for d in report.diagnostics)
    data["SurveyElements"][-1]["Payload"]["Logic"]["0"]["0"]["QuestionID"] = "QIDunused"
    inactive = import_qsf(data, allocation_scope="test")
    assert not inactive.quotas and not inactive.survey._state_before_writes


def test_overlapping_quotas_record_all_matches_at_the_first_full_stage():
    data = automatic(0)
    group, first = data["SurveyElements"][-2:]
    extra = deepcopy(first)
    extra["PrimaryAttribute"] = extra["Payload"]["ID"] = "QO_B"
    extra["Payload"]["Occurrences"] = 20
    group["Payload"]["Quotas"].append("QO_B")
    data["SurveyElements"].append(extra)
    result = import_qsf(data, allocation_scope="both")
    assert not result.diagnostics
    answer = run(result.survey, [("1", "Woman", "")])[0].answer
    for plan in result.quotas:
        assert answer[plan["exit_records"][0]["question"]] == "counted"
        assert answer[plan["exit_question"]] == "QuotaMet"
        assert not answer.get(plan["question"])
    assert not answer.get("end")


def test_count_qualifying_early_exits_and_skip_excluded_ones():
    data = automatic(1)
    root = next(e["Payload"] for e in data["SurveyElements"] if e["Element"] == "FL")
    from tests.surveys.test_qsf_stratified_allocation import branch

    exit_node = dict(
        Type="EndSurvey",
        FlowID="FL_exit",
        EndingType="Advanced",
        Options={"ResponseFlag": "Screened", "SurveyTermination": "DefaultMessage"},
    )
    root["Flow"].insert(1, branch("QIDgender", 1, [exit_node], "FL_early"))
    for count in ("Yes", "No"):
        exit_node["Options"]["CountQuotas"] = count
        result = import_qsf(data, allocation_scope="early" + count)
        assert not result.diagnostics
        (plan,) = result.quotas
        first, second = [
            run(result.survey, [(i, "Woman", "")])[0].answer for i in ("1", "2")
        ]
        assert first[result.flow_endings[0]["question"]] == "Screened"
        assert not first.get(plan["question"])
        assert (second.get(plan["exit_question"]) == "QuotaMet") == (count == "Yes")


def test_page_break_precedes_quota_and_custom_completion():
    data = automatic(
        0,
        EndingType="Advanced",
        SurveyTermination="DisplayMessage",
        EOSMessageLibrary="lib",
        EOSMessage="msg",
    )
    blocks = next(e["Payload"] for e in data["SurveyElements"] if e["Element"] == "BL")
    root = next(e["Payload"] for e in data["SurveyElements"] if e["Element"] == "FL")
    blocks[0]["BlockElements"].extend(
        [{"Type": "Page Break"}, *blocks[-1]["BlockElements"]]
    )
    root["Flow"].pop()
    result = import_qsf(
        data, allocation_scope="message", completion_messages={"lib": {"msg": "Full."}}
    )
    assert not result.diagnostics
    (plan,) = result.quotas
    assert result.flow_endings[0]["completion_text"] == "Full."
    assert result.survey.question_names[:2] == ["gender", plan["checks"][0]["question"]]
    assert not run(result.survey, [("1", "Woman", "")])[0].answer.get("end")


def test_cli_guides_rebuild_and_rehearse_completion_quota(tmp_path, monkeypatch):
    import json
    import runpy
    from click.testing import CliRunner
    from edsl.__main__ import app

    monkeypatch.chdir(tmp_path)
    runner = CliRunner()

    def invoke(*args):
        result = runner.invoke(app, args)
        assert result.exit_code == 0, result.output
        return json.loads(result.output)["data"]

    (tmp_path / "input.qsf").write_text(json.dumps(automatic()))
    imported = invoke(
        "surveys",
        "import-qsf",
        "input.qsf",
        "--output",
        "direct.ep",
        "--allocation-scope",
        "study",
        "--strict",
    )
    (plan,) = imported["completion_quotas"]
    assert plan["checks"][0]["after"] == "gender"
    shown = invoke("surveys", "show", "direct.ep")
    assert shown["quota_guide"] == imported["quota_guide"]
    (counter,) = shown["completion_quotas"]
    assert set(counter["record_questions"]) == {
        plan["question"],
        plan["exit_records"][0]["question"],
    }
    recipe = invoke(*shown["quota_guide"].split()[1:])["files"][0]["content"]
    (tmp_path / "demo.py").write_text(recipe.split("```python\n")[1].split("```")[0])
    runpy.run_path("demo.py")
    (saved,) = invoke("surveys", "show", "stores.ep")["completion_quotas"]
    assert saved["record_questions"] == ["receipt"]


def test_later_question_skip_counts_an_earlier_match():
    data = automatic()
    blocks = next(e["Payload"] for e in data["SurveyElements"] if e["Element"] == "BL")
    root = next(e["Payload"] for e in data["SurveyElements"] if e["Element"] == "FL")
    blocks[1]["BlockElements"][0]["SkipLogic"] = [
        {
            "SkipLogicID": 1,
            "Condition": "NotEmpty",
            "SkipToDestination": "ENDOFSURVEY",
            "ChoiceLocator": "q://QIDcontrol/ChoiceTextEntryValue",
        }
    ]
    root["Flow"].insert(1, dict(Type="Block", ID="BL_1", FlowID="FL_1"))
    report = import_qsf(data, allocation_scope="skip")
    assert not report.diagnostics
    (quota,) = report.quotas
    first, second = [
        run(report.survey, [(i, "Woman", "")])[0].answer for i in ("1", "2")
    ]
    assert not first.get("end") and first[quota["question"]] == "counted"
    assert second[quota["exit_question"]] == "QuotaMet"
    assert not second.get("control")
