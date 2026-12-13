"""Route on respondent-specific text supplied through an attached ScenarioList."""

import pytest

from edsl import Model, Scenario, ScenarioList, Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument


def source():
    data = instrument([["entry"], ["followup"], ["end"]])
    root = data["SurveyElements"][-1]["Payload"]
    entry, followup, end = root["Flow"]
    field = {"Field": "site", "Type": "Recipient", "VariableType": "Nominal"}
    declaration = {
        "Type": "EmbeddedData",
        "FlowID": "FL_input",
        "EmbeddedData": [field],
    }
    test = {
        "Type": "Expression",
        "LogicType": "EmbeddedField",
        "LeftOperand": "site",
        "Operator": "NotEqualTo",
        "RightOperand": "excluded",
    }
    branch = {
        "Type": "Branch",
        "FlowID": "FL_gate",
        "Flow": [followup],
        "BranchLogic": {"Type": "BooleanExpression", "0": {"Type": "If", "0": test}},
    }
    root["Flow"] = [declaration, entry, branch, end]
    return data, field, test


@pytest.mark.parametrize("metadata", [{}, {"FlowOnly": False}])
def test_recipient_scenario_controls_reopened_survey_and_local_interviews(metadata):
    data, field, _ = source()
    field.update(metadata)
    report = import_qsf(data)
    assert not report.diagnostics
    (binding,) = [
        r for r in report.assignments if r.get("kind") == "recipient_scenario_input"
    ]
    reader = binding["fields"]["site"]
    survey = Survey.from_dict(report.survey.to_dict())
    scenarios = ScenarioList(
        [
            Scenario({"site": "salford"}),
            Scenario({"site": "excluded"}),
            Scenario({}),
            Scenario({"site": None}),
        ]
    )
    result = (
        survey.by(scenarios)
        .by(Model("test", canned_response="ok"))
        .run(
            cache=False,
            disable_remote_inference=True,
            disable_remote_cache=True,
            progress_bar=False,
            stop_on_exceptions=True,
        )
    )
    actual = {r.answer[reader]: r.answer.get("followup") for r in result}
    assert actual == {"salford": "ok", "excluded": None, "": "ok"}


@pytest.mark.parametrize(
    "case", ["numeric", "script", "rewrite", "hidden", "piped", "flow_only", "system"]
)
def test_unknown_or_mutable_recipient_inputs_keep_unresolved_branch(case):
    data, field, test = source()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    if case == "numeric":
        test["RightOperand"] = "01"
    elif case == "script":
        data["SurveyElements"][0]["Payload"]["QuestionJS"] = (
            "Qualtrics.SurveyEngine.addOnload(function(){Qualtrics.SurveyEngine.setEmbeddedData('site','excluded');});"
        )
    elif case == "rewrite":
        flow.insert(
            2,
            {
                "Type": "EmbeddedData",
                "FlowID": "FL_later",
                "EmbeddedData": [{"Type": "Custom", "Field": "site", "Value": "other"}],
            },
        )
    elif case == "flow_only":
        field["FlowOnly"] = True
    elif case == "hidden":
        field["DataVisibility"] = "Private"
    elif case == "piped":
        test["RightOperand"] = "${e://Field/other}"
    else:
        test["LeftOperand"] = field["Field"] = "Q_TotalDuration"
    report = import_qsf(data)
    if case == "rewrite":
        assert not any(
            p.get("kind") == "recipient_scenario_input" for p in report.assignments
        )
    else:
        assert any(d.feature == "BranchLogic" for d in report.diagnostics)


@pytest.mark.parametrize("placement", ["entry", "after_page", "mixed"])
@pytest.mark.parametrize("self_reference", [False, True])
def test_text_codes_route_at_the_declaration_in_a_saved_survey(
    placement, self_reference
):
    data, field, test = source()
    if self_reference:
        field.update(Type="Custom", Value="${e://Field/site}")
    test.update(Operator="EqualTo", RightOperand="1")
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    if placement == "after_page":
        flow[0], flow[1] = flow[1], flow[0]
    elif placement == "mixed":
        flow[0]["EmbeddedData"].append(
            {"Type": "Custom", "Field": "country", "Value": "${loc://CountryName}"}
        )
    report = import_qsf(data)
    assert [d.feature for d in report.diagnostics] == (
        ["EmbeddedData"] if placement == "mixed" else []
    )
    (binding,) = [
        a for a in report.assignments if a["kind"] == "recipient_scenario_input"
    ]
    reader = binding["fields"]["site"]
    survey = Survey.from_dict(report.survey.to_dict())
    assert (
        survey.question_names.index(reader) > survey.question_names.index("entry")
    ) == (placement == "after_page")
    rows = [{"site": "1"}, {"site": "0"}, {"site": "01"}, {"site": None}, {}]
    results = (
        survey.by(ScenarioList([Scenario(row) for row in rows]))
        .by(Model("test", canned_response="ok"))
        .run(
            cache=False,
            disable_remote_inference=True,
            disable_remote_cache=True,
            progress_bar=False,
            stop_on_exceptions=True,
        )
    )
    assert sorted(
        (r.answer[reader], bool(r.answer.get("followup"))) for r in results
    ) == [("", False), ("", False), ("0", False), ("01", False), ("1", True)]


def test_branch_before_a_recipient_declaration_stays_unresolved():
    data, _, _ = source()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    flow.insert(2, flow.pop(0))
    report = import_qsf(data)
    assert any(d.feature == "BranchLogic" for d in report.diagnostics)


@pytest.mark.parametrize(
    "case", ["other", "prefix", "duplicate", "mutable", "private", "typed", "late"]
)
def test_only_unambiguous_incoming_text_is_a_scenario_input(case):
    data, field, _ = source()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    field.update(Type="Custom", Value="${e://Field/site}")
    if case == "other":
        field["Value"] = "${e://Field/Site}"
    elif case == "prefix":
        field["Value"] = "Group ${e://Field/site}"
    elif case == "duplicate":
        flow[0]["EmbeddedData"].append(dict(field, Field="SITE"))
    elif case == "mutable":
        flow.insert(
            2,
            dict(flow[0], FlowID="FL_write", EmbeddedData=[dict(field, Value="later")]),
        )
    elif case == "private":
        field["DataVisibility"] = "Private"
    elif case == "typed":
        field["VariableType"] = "Scale"
    else:
        flow.insert(2, flow.pop(0))
    result = import_qsf(data)
    if case != "mutable":
        assert any(d.feature == "BranchLogic" for d in result.diagnostics)
    if case != "late":
        assert not any(
            a["kind"] == "recipient_scenario_input" for a in result.assignments
        )
