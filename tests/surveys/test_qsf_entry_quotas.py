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
    guide = invoke(*result["quota_guide"].split()[1:])["files"][0]["content"]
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
