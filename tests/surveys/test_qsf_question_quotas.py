"""Question visibility observes the quota before the page and counts at exit."""

import json
from copy import deepcopy

import pytest
from click.testing import CliRunner

from edsl import Survey
from edsl.__main__ import app
from edsl.coop.coop_humanize_schema import validate_humanize_schema
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_direct_quotas import automatic
from tests.surveys.test_qsf_stratified_allocation import run


def visibility(limit=1, *, cross=False):
    data = automatic(limit)
    elements = data["SurveyElements"]
    blocks = next(e["Payload"] for e in elements if e["Element"] == "BL")
    # The last question stays on the same page as the quota target.
    flow = next(e["Payload"] for e in elements if e["Element"] == "FL")["Flow"]
    flow.pop()
    blocks[0]["BlockElements"].extend(blocks[-1]["BlockElements"])
    counter = elements[-1]["Payload"]
    target = "QIDgender"
    if cross:
        target = "QIDcontrol"
        blocks[0]["BlockElements"][1:1] = blocks[1]["BlockElements"]
        for qid in ("QIDgender", target):
            payload = next(e["Payload"] for e in elements if e.get("PrimaryAttribute") == qid)
            payload.update(QuestionType="DB", Selector="TB")
            payload.pop("Choices", None)
            payload.pop("ChoiceOrder", None)
        counter["Logic"]["0"]["0"].update(
            Operator="Displayed", ChoiceLocator="q://QIDgender/DisplayableQuestion/1",
            LeftOperand="q://QIDgender/QuestionDisplayed",
        )
    counter.update(QuotaAction="DontDisplayQuestion", ActionElement=target, ActionInfo={
        "Type": "BooleanExpression", "0": {"Type": "If", "0": {
            "ActionType": "DontDisplayQuestion", "Type": "Expression",
            "LogicType": "QuotaAction", "HideQuestion": target,
        }}
    })
    return data


def test_question_quota_reloads_and_hides_only_the_matching_control(tmp_path):
    data = visibility()
    original = deepcopy(data)
    report = import_qsf(data, allocation_scope="followup")
    assert data == original and not report.diagnostics
    (plan,) = report.quotas
    assert plan["action"] == "DontDisplayQuestion"
    assert plan["hidden_qid"] == plan["counted_qid"] == "QIDgender"
    check, match = plan["checks"]
    assert check["before_qid"] == "QIDgender" and match["after"] == "end"
    path = tmp_path / "followup.ep"
    report.survey.git.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    validate_humanize_schema(survey, report.humanize_schema)
    for rid, choice, counted, open_page in [
        ("a", "Man", False, True),
        ("b", "Woman", True, True),
        ("c", "Woman", False, False),
    ]:
        result = run(survey, [(rid, choice, "")])[0].answer
        assert result["end"] == "ok"
        assert result[check["question"]] == ("open" if open_page else "met")
        assert (result.get("gender") == choice) == open_page
        assert (result.get(plan["question"]) == "counted") == counted


def test_exposure_can_count_a_different_message_even_when_the_target_is_hidden():
    report = import_qsf(visibility(cross=True), allocation_scope="exposure")
    assert {d.feature for d in report.diagnostics} == {"StimulusContext"}
    (plan,) = report.quotas
    assert plan["hidden_qid"] == "QIDcontrol" and plan["counted_qid"] == "QIDgender"
    for i in range(2):
        result = run(report.survey, [(str(i), "ok", "")])[0].answer
        assert result["gender"] and result["end"] == "ok"
        assert bool(result.get("control")) == (i == 0)
        assert result[plan["question"]] == "counted"


@pytest.mark.parametrize("change", ["target", "locator", "operator", "scope", "duplicate", "group"])
def test_ambiguous_visibility_does_not_increment_a_partial_group(change):
    data = visibility()
    quota = data["SurveyElements"][-1]["Payload"]
    if change == "target":
        quota["ActionElement"] = "QIDend"
    elif change == "locator":
        quota["ActionInfo"]["0"]["0"]["HideQuestion"] = "QIDother"
    elif change == "operator":
        quota["Logic"]["0"]["0"]["Operator"] = "NotSelected"
    elif change == "duplicate":
        other = deepcopy(data["SurveyElements"][-1])
        other["Payload"]["ID"] = other["PrimaryAttribute"] = "QO_B"
        data["SurveyElements"][-2]["Payload"]["Quotas"].append("QO_B")
        data["SurveyElements"].append(other)
    elif change == "group":
        data["SurveyElements"][-2]["Payload"]["MultipleMatch"] = "PlaceInOne"
    report = import_qsf(data, allocation_scope=None if change == "scope" else "test")
    assert any(d.feature == "Quota" for d in report.diagnostics)
    assert not report.survey._state_before_writes


def test_cli_distinguishes_visibility_and_count_conditions(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "input.qsf").write_text(json.dumps(visibility(0, cross=True)))
    result = CliRunner().invoke(app, [
        "surveys", "import-qsf", "input.qsf", "--output", "test.ep",
        "--allocation-scope", "study",
    ])
    assert result.exit_code == 0, result.output
    (plan,) = json.loads(result.output)["data"]["completion_quotas"]
    assert plan["checks"][0]["before_qid"] == plan["hidden_qid"] == "QIDcontrol"
    assert plan["counted_qid"] == "QIDgender" and plan["limit"] == 0


def test_hidden_display_is_not_a_completion_and_keeps_its_page_neighbors():
    data = visibility(0, cross=True)
    counter = data["SurveyElements"][-1]["Payload"]
    counter["Logic"]["0"]["0"].update(
        QuestionID="QIDcontrol",
        ChoiceLocator="q://QIDcontrol/DisplayableQuestion/1",
        LeftOperand="q://QIDcontrol/QuestionDisplayed",
    )
    blocks = next(e["Payload"] for e in data["SurveyElements"] if e["Element"] == "BL")
    blocks[0]["BlockElements"].insert(1, {"Type": "Page Break"})
    report = import_qsf(data, allocation_scope="full")
    assert {d.feature for d in report.diagnostics} == {"StimulusContext"}
    (plan,) = report.quotas
    gate = plan["checks"][0]["question"]
    order = report.survey.question_names
    assert order.index("gender") < order.index(gate) < order.index("control")
    result = run(report.survey, [("1", "ok", "")])[0].answer
    assert result[gate] == "met" and result["end"] == "ok"
    assert not result.get("control") and not result.get(plan["question"])
