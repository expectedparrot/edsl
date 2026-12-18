"""A post-block check travels with its controller in a full permutation."""

from copy import deepcopy

import pytest

from edsl import Agent, Model, Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import randomizer
from tests.surveys.test_qsf_quotas import quota_survey
from tests.surveys.test_qsf_stratified_allocation import branch, source


def write(name, value):
    return {
        "Type": "EmbeddedData", "FlowID": name,
        "EmbeddedData": [{"Field": "code", "Type": "Custom", "Value": value}],
    }


def study():
    data = source()
    elements = data["SurveyElements"]
    elements[1]["Payload"].update(
        QuestionType="Matrix", Selector="Likert", SubSelector="SingleAnswer",
        Choices={"7": {"Display": "Select high"}, "1": {"Display": "Other"}},
        ChoiceOrder=["1", "7"],
        Answers={"1": {"Display": "Low"}, "2": {"Display": "High"}},
        Validation={"Settings": {"ForceResponse": "ON", "Type": "None"}},
    )
    intro, other, end = ({"Type": "Block", "ID": f"BL_{i}", "FlowID": f"FL_{i}"} for i in (0, 2, 3))
    grid = {"Type": "Block", "ID": "BL_1", "FlowID": "FL_1"}
    condition = branch("QIDcontrol", "7/2", [write("FL_write", "check")], "FL_check")
    condition["BranchLogic"]["0"]["0"]["Operator"] = "NotSelected"
    gated = branch("QIDgender", "1", [grid, condition], "FL_gated")
    draw = randomizer([gated, other], EvenPresentation=True)
    early = deepcopy(quota_survey()["SurveyElements"][-3]["Payload"]["Flow"][1]["Flow"][0])
    decline = branch("QIDgender", "2", [early], "FL_decline")
    root = elements[-1]["Payload"]
    root["Flow"] = [intro, decline, write("FL_init", "before"), draw, end, write("FL_done", "complete")]
    quota = quota_survey(20)["SurveyElements"][-1]
    quota["Payload"]["Logic"]["0"]["0"] = {
        "Type": "Expression", "LogicType": "EmbeddedField", "LeftOperand": "code",
        "Operator": "EqualTo", "RightOperand": "complete",
    }
    elements.append(quota)
    return data, root["Flow"], draw, condition


def answer(self, question, scenario):
    if question.question_name == "gender":
        return self.traits["gate"]
    if question.question_name == "control":
        return {"Select high": self.traits["choice"], "Other": "Low"}
    return "ok"


def test_local_matrix_result_and_final_counter_survive_reopen(tmp_path):
    data, *_ = study()
    original = deepcopy(data)
    report = import_qsf(data, allocation_scope="attention")
    assert data == original
    assert not [d for d in report.diagnostics if d.feature in ("Randomizer", "Quota", "BranchLogic")]
    path = str(tmp_path / "study.ep")
    report.survey.git.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    plans = {a.get("flow_id"): a for a in report.assignments}
    local = plans["FL_write"]["fields"]["code"]
    marker = plans["FL_write"]["condition_question"]
    final = plans["FL_done"]["fields"]["code"]
    counter, = report.quotas
    assert counter["checks"][0]["after"] == final
    assert counter["excluded_endings"] == ["FL_over"]
    orders = set()
    for seed in range(20):
        names = survey.draw_question_plan(order_seed=seed)["order"]
        start = names.index("control")
        assert names[start:start + 3] == ["control", marker, local]
        orders.add(start < names.index("treatment"))
    assert orders == {True, False}
    for i, (gate, choice, code) in enumerate([
        ("Woman", "Low", "check"), ("Woman", "High", "before"),
        ("Nonbinary", "Low", "before"), ("Man", "Low", None),
    ]):
        person = Agent(traits={"respondent_id": str(i), "gate": gate, "choice": choice})
        person.add_direct_question_answering_method(answer)
        result = survey.by(person).by(Model("test")).run(
            cache=False, disable_remote_inference=True, disable_remote_cache=True,
            progress_bar=False, stop_on_exceptions=True,
        )[0].answer
        assert result.get(local) == code
        assert (result.get(counter["question"]) == "counted") == (code is not None)
        assert (result.get(final) == "complete") == (code is not None)


@pytest.mark.parametrize("case", ["other_reader", "other_writer", "subset", "wrong_source", "unknown"])
def test_ambiguous_or_partial_draw_stays_under_review(case):
    data, flow, draw, condition = study()
    if case == "other_reader":
        data["SurveyElements"][2]["Payload"]["QuestionText"] = "Code ${e://Field/code}"
    elif case == "other_writer":
        draw["Flow"].append(write("FL_duplicate", "other"))
        draw["SubSet"] = 3
    elif case == "subset":
        draw["SubSet"] = 1
    elif case == "wrong_source":
        condition["BranchLogic"]["0"]["0"]["QuestionID"] = "QIDtreatment"
    else:
        condition["BranchLogic"]["0"]["0"]["ChoiceLocator"] = "q://QIDcontrol/SelectableChoice/99/2"
    report = import_qsf(data, allocation_scope="attention")
    assert any(d.feature == "Randomizer" for d in report.diagnostics)
    assert not any(a["kind"] == "block_order" for a in report.assignments)


@pytest.mark.parametrize("case", ["countable", "automatic"])
def test_no_final_override_when_an_earlier_exit_can_count(case):
    data, flow, *_ = study()
    if case == "countable":
        other = deepcopy(flow[1])
        other["FlowID"] = "FL_other"
        other["Flow"][0]["FlowID"] = "FL_countable"
        other["Flow"][0]["Options"]["CountQuotas"] = "Yes"
        other["BranchLogic"]["0"]["0"]["ChoiceLocator"] = "q://QIDgender/SelectableChoice/3"
        flow.insert(-1, other)
    else:
        data["SurveyElements"][-1]["Payload"]["QuotaAction"] = "EndCurrentSurvey"
    report = import_qsf(data, allocation_scope="attention")
    assert any(d.feature == "Quota" for d in report.diagnostics)


def test_shuffled_stop_keeps_its_fields_and_excludes_quota():
    data, flow, draw, condition = study()
    shown = deepcopy(condition["BranchLogic"]["0"]["0"])
    shown.update(Operator="Displayed", LeftOperand="q://QIDcontrol/ChoiceDisplayed/7/2")
    condition["BranchLogic"]["1"] = {"Type": "AndIf", "0": shown}
    stop = deepcopy(flow[1]["Flow"][0])
    stop["FlowID"] = "FL_screen"
    stop["Options"].update(
        SurveyTermination="Redirect", ResponseFlag="Screened",
        EOSRedirectURL="https://example.org/?id=${e://Field/id}",
    )
    condition["Flow"].append(stop)
    report = import_qsf(data, allocation_scope="group_exit")
    assert not any(d.feature in ("Quota", "BranchLogic", "Randomizer") for d in report.diagnostics)
    assert any(d.category == "deployment_redirect" for d in report.diagnostics)
    quota, = report.quotas
    assert "FL_screen" in quota["excluded_endings"]
    exit_plan, = [e for e in report.flow_endings if e["flow_id"] == "FL_screen"]
    write_plan, = [a for a in report.assignments if a["kind"] == "exit_literal_write"]
    survey = Survey.from_dict(report.survey.to_dict())
    for choice in ["Low", "High"]:
        person = Agent(traits={"respondent_id": choice, "gate": "Woman", "choice": choice})
        person.add_direct_question_answering_method(answer)
        result = survey.by(person).by(Model("test")).run(
            cache=False, disable_remote_inference=True, disable_remote_cache=True,
            progress_bar=False, stop_on_exceptions=True,
        )[0].answer
        screened = choice == "Low"
        assert (result.get(exit_plan["question"]) == "Screened") == screened
        assert (result.get(write_plan["fields"]["code"]) == "check") == screened
        assert (result.get(quota["question"]) == "counted") != screened
        assert (result.get("end") == "ok") != screened


def test_shuffled_check_guide_and_assignment(tmp_path):
    import json
    from click.testing import CliRunner
    from edsl.__main__ import app

    path = tmp_path / "attention.qsf"
    path.write_text(json.dumps(study()[0]))
    result = CliRunner().invoke(app, [
        "surveys", "import-qsf", str(path), "--allocation-scope", "attention",
        "--output", str(tmp_path / "survey.ep"),
    ])
    assert result.exit_code == 0, result.output
    receipt = json.loads(result.output)["data"]
    check, = receipt["shuffled_checks"]
    assert check["branch_flow_id"] == "FL_check" and check["flow_id"] == "FL_write"
    assert check["block"] and check["order"] and check["condition_question"]
    assert any(g.endswith("/shuffled-page-fields.md") for g in receipt["randomization_guides"])


def test_group_screen_retains_discard_while_automatic_quotas_need_review():
    data, flow, draw, condition = study()
    quota = data["SurveyElements"][-1]["Payload"]
    quota.update(QuotaAction="EndCurrentSurvey", LogicType="Cross")
    group = draw["Flow"][0]
    group["Type"] = "Group"
    del group["BranchLogic"]
    stop = dict(Type="EndSurvey", EndingType="Advanced", FlowID="FL_drop", Options=dict(
        Advanced="true", CountQuotas="No", IgnoreResponse="Yes", AnonymizeResponse="Yes",
        SurveyTermination="DefaultMessage", ResponseFlag="Screened",
    ))
    condition["Flow"].append(stop)
    report = import_qsf(data, allocation_scope="shuffle")
    assert any(d.category == "pending_discard_quota" for d in report.diagnostics)
    assert not report.quotas and not any(d.feature == "Randomizer" for d in report.diagnostics)
    plan, = [a for a in report.assignments if a["kind"] == "block_order"]
    arm, = [a for a in plan["blocks"].values() if "control" in a]
    ending, = [e for e in report.flow_endings if e["flow_id"] == "FL_drop"]
    assert arm[-1] == ending["question"] and ending["discard_response"]
    assert ending["question"] in report.humanize_schema["survey"]["discard_on_exit"]
    stop["Options"]["CountQuotas"] = "Yes"
    report = import_qsf(data, allocation_scope="shuffle")
    assert any(d.feature == "Randomizer" for d in report.diagnostics)
    assert not any(e["flow_id"] == "FL_drop" for e in report.flow_endings)


def test_unresolved_draw_retains_only_private_submitted_choice_pipes():
    from tests.surveys.test_qsf_native_randomization import instrument

    data = instrument([["pick"], ["inside"], ["sibling"], ["outside"]])
    pick, inside, sibling, outside, blocks, flow = [e["Payload"] for e in data["SurveyElements"]]
    pick.update(QuestionType="MC", Selector="SAVR", ChoiceOrder=["4", "7"],
                Choices={"4": {"Display": "Rise"}, "7": {"Display": "Fall"}})
    for message in (inside, sibling, outside):
        message.update(QuestionType="DB", Selector="TB",
                       QuestionText="Prediction: ${q://QIDpick/ChoiceGroup/SelectedChoices}")
    a, b, c, d = flow["Flow"]
    first = branch("QIDmissing", "1", [a, write("FL_between", "1"), b], "FL_arm1")
    second = branch("QIDmissing", "1", [c], "FL_arm2")
    flow["Flow"] = [randomizer([first, second], EvenPresentation=True, SubSet=1), d]
    report = import_qsf(data, allocation_scope="local")
    assert any(d.feature == "Randomizer" for d in report.diagnostics)
    saved = Survey.from_dict(report.survey.to_dict())
    for choice in ("Rise", "Fall"):
        assert saved["inside"].render({"pick": {"answer": choice}}).question_text == "Prediction: " + choice
    assert saved["inside"].render({}).question_text.strip() == "Prediction:"
    assert all("${q://" in saved[name].question_text for name in ("sibling", "outside"))
    first["Flow"].reverse()
    assert "${q://" in import_qsf(data, allocation_scope="local").survey["inside"].question_text
