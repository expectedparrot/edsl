"""Use externally verified panel data only after reaching a lookup."""

from copy import deepcopy

import pytest

from edsl import Model, Scenario, ScenarioList, Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_recipient_scenarios import source


def panel_source():
    data, field, test = source()
    test["RightOperand"] = "."
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    declaration, entry, branch, end = flow
    declaration["Options"] = {"VarTypes": ""}
    declaration["EmbeddedData"].extend([
        dict(Field="detail", Type="Recipient"),
        dict(Field="unused", Type="Recipient"),
        dict(Field="wave", Type="Custom", Value="3"),
    ])
    panel = dict(Type="Authenticator", FlowID="FL_panel", Flow=[declaration],
                 PanelData={"LogicType": "Panel"},
                 Options=dict(allowRetake=False, loadExistingSession=False))
    data["SurveyElements"][1]["Payload"]["QuestionText"] = "Earlier response ${e://Field/detail}"
    flow[:] = [entry, panel, branch, end]
    return data


def test_lookup_needs_external_success_before_reading_fields(tmp_path):
    data = panel_source()
    original = deepcopy(data)
    result = import_qsf(data)
    assert data == original and {d.feature for d in result.diagnostics} == {"Authenticator", "EmbeddedData"}
    panel, inputs, literal = result.assignments
    assert panel["kind"] == "panel_lookup"
    assert panel["recipient_fields"] == ["site", "detail"]
    assert set(inputs["fields"]) == {"site", "detail"}
    assert panel["declaration_flow_id"] == inputs["flow_id"]
    path = tmp_path / "panel.ep"
    result.survey.git.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    assert "| verbatim" in survey["followup"].question_text
    verified = panel["verified_field"]
    rows = [{verified: v, "site": "A"} for v in [True, False, 1, "true", None]]
    rows.extend([{"site": "A"}, {verified: True, "site": "."}])
    scenarios = ScenarioList([Scenario(dict(row, ix=i, detail="literal")) for i, row in enumerate(rows)])
    results = survey.by(scenarios).by(Model("test", canned_response="ok")).run(
        cache=False, disable_remote_inference=True, disable_remote_cache=True,
        progress_bar=False, stop_on_exceptions=True,
    )
    answers = {row.scenario["ix"]: row.answer for row in results}
    for i in range(len(rows)):
        answer = answers[i]
        assert answer["entry"] == "ok"
        allowed = i in (0, 6)
        assert answer[panel["question"]] == int(allowed)
        assert answer.get(inputs["fields"]["detail"]) == ("literal" if allowed else None)
        assert answer.get(literal["fields"]["wave"]) == ("3" if allowed else None)
        assert answer.get("followup") == ("ok" if i == 0 else None)
        assert answer.get("end") == ("ok" if allowed else None)


@pytest.mark.parametrize("case", ["nested", "branch", "rewrite", "private", "script", "resume", "extra"])
def test_unknown_panel_action_remains_unresolved(case):
    data = panel_source()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    panel = flow[1]
    fields = panel["Flow"][0]["EmbeddedData"]
    if case == "nested":
        flow[1] = dict(Type="Group", FlowID="FL_group", Flow=[panel])
    elif case == "branch":
        panel["BranchLogic"] = flow[2]["BranchLogic"]
    elif case == "rewrite":
        fields.append(dict(Field="SITE", Type="Recipient"))
    elif case == "private":
        fields[0]["DataVisibility"] = "Private"
    elif case == "script":
        data["SurveyElements"][0]["Payload"]["QuestionJS"] = "custom();"
    elif case == "resume":
        panel["Options"]["loadExistingSession"] = True
    else:
        panel["Flow"].append(flow.pop())
    result = import_qsf(data)
    assert not any(a.get("kind") == "panel_lookup" for a in result.assignments)
    assert {"Authenticator", "BranchLogic"} <= {d.feature for d in result.diagnostics}


def test_panel_column_used_only_by_a_choice_is_bound():
    data = panel_source()
    follow = data["SurveyElements"][1]["Payload"]
    follow.update(QuestionType="MC", Selector="SAVR", QuestionText="Choose",
                  Choices={"1": {"Display": "${e://Field/detail}"}, "2": {"Display": "Other"}},
                  ChoiceOrder=["1", "2"])
    result = import_qsf(data)
    panel, inputs = result.assignments[:2]
    assert panel["recipient_fields"] == ["site", "detail"]
    field = inputs["fields"]["detail"]
    item = result.survey["followup"].render({field: {"answer": "Other"}})
    assert item.option_labels == {"choice_1": "Other", "choice_2": "Other"}


@pytest.mark.parametrize("placement", ["following", "enclosing"])
def test_panel_declaration_position_and_encoded_columns(placement):
    data = panel_source()
    elements = data["SurveyElements"]
    flow = elements[-1]["Payload"]["Flow"]
    entry, panel, branch, end = flow
    declaration, = panel.pop("Flow")
    extra = dict(Type="EmbeddedData", FlowID="FL_goals", EmbeddedData=[
        dict(Field="Study goal 1", Type="Recipient"),
        dict(Field="Unused goal 2", Type="Recipient"),
    ])
    elements[1]["Payload"]["QuestionText"] = "Earlier goal ${e://Field/Study%20goal%201}"
    if placement == "following":
        flow[:] = [entry, panel, declaration, extra, branch, end]
    else:
        panel["Flow"] = [declaration, extra, entry, branch, end]
        flow[:] = [panel]
    before = deepcopy(data)
    report = import_qsf(data)
    assert data == before
    assert {d.feature for d in report.diagnostics} == {"Authenticator", "EmbeddedData"}
    lookup = report.assignments[0]
    assert lookup["declaration_placement"] == placement
    assert lookup["declaration_flow_id"] == declaration["FlowID"]
    assert lookup["recipient_fields"] == ["site"]
    readers = [a for a in report.assignments if a.get("kind") == "recipient_scenario_input"]
    assert set(readers[1]["fields"]) == {"Study goal 1"}
    goal = readers[1]["fields"]["Study goal 1"]
    survey = Survey.from_dict(report.survey.to_dict())
    assert goal + ".answer | verbatim" in survey["followup"].question_text
    flag = lookup["verified_field"]
    rows = ScenarioList([
        Scenario({"ix": ix, "site": site, "Study goal 1": "Visit {{ site }}", flag: ok})
        for ix, (site, ok) in enumerate([("A", True), (".", True), ("A", False), ("A", "true")])
    ])
    results = survey.by(rows).by(Model("test", canned_response="ok")).run(
        cache=False, disable_remote_inference=True, disable_remote_cache=True,
        progress_bar=False, stop_on_exceptions=True,
    )
    answers = {r.scenario["ix"]: r.answer for r in results}
    assert len(answers) == 4
    for ix, answer in answers.items():
        assert answer.get(goal) == ("Visit {{ site }}" if ix < 2 else None)
        assert answer.get("entry") == ("ok" if ix < 2 or placement == "following" else None)
        assert answer.get("followup") == ("ok" if ix == 0 else None)
        assert answer.get("end") == ("ok" if ix < 2 else None)


@pytest.mark.parametrize("case", ["gap", "partial", "unknown", "different_case", "invalid_label"])
def test_panel_declaration_must_be_unambiguous(case):
    data = panel_source()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    entry, panel, branch, end = flow
    declaration, = panel.pop("Flow")
    flow[:] = [entry, panel, declaration, branch, end]
    if case == "gap":
        flow[:] = [panel, entry, declaration, branch, end]
    elif case == "partial":
        flow[:] = [panel, end]
        panel["Flow"] = [declaration, entry, branch]
    elif case == "unknown":
        panel["Options"]["reauthenticateSession"] = True
    elif case == "different_case":
        declaration["EmbeddedData"].append(dict(Field="SITE", Type="Recipient"))
    else:
        declaration["EmbeddedData"].append(dict(Field="Goal  1", Type="Recipient"))
    report = import_qsf(data)
    assert not any(a.get("kind") == "panel_lookup" for a in report.assignments)
    assert any(d.feature == "Authenticator" for d in report.diagnostics)
