"""External quality signals must be supplied for each respondent."""

import pytest

from edsl import Model, Scenario, ScenarioList, Survey
from edsl.coop.coop_humanize_schema import SurveyHumanizeSchema
from edsl.coop.response_quality import quality_value_valid
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_recipient_scenarios import source


def screen():
    data, _, test = source()
    root = data["SurveyElements"][-1]["Payload"]["Flow"]
    group = root[2]["BranchLogic"]["0"]
    fields = root[0]["EmbeddedData"]
    fields.clear()
    for i, (key, kind, op, threshold) in enumerate([
        ("Q_BallotBoxStuffing", "String", "EqualTo", "True"),
        ("Q_RelevantIDDuplicate", "String", "EqualTo", "True"),
        ("Q_RecaptchaScore", "Scale", "LessThanOrEqual", "0.5"),
        ("Q_RelevantIDDuplicateScore", "Scale", "GreaterThanOrEqual", "75"),
        ("Q_RelevantIDFraudScore", "Scale", "GreaterThanOrEqual", "30"),
    ]):
        fields.append(dict(Field=key, VariableType=kind, Type="Recipient"))
        group[str(i)] = dict(test, LeftOperand=key, RightOperand=threshold, Operator=op)
        if i:
            group[str(i)]["Conjuction"] = "Or"
    return data


VALID = dict(Q_BallotBoxStuffing=False, Q_RelevantIDDuplicate=False,
             Q_RecaptchaScore=0.51, Q_RelevantIDDuplicateScore=74, Q_RelevantIDFraudScore=0)


def provider_screen():
    data = screen()
    data["SurveyElements"][-1]["Payload"]["Flow"].pop(0)
    data["SurveyElements"].insert(0, {"Element": "SO", "Payload": {
        "BallotBoxStuffingPrevention": "true", "RelevantID": True, "RecaptchaV3": "true"
    }})
    return data


def string_screen():
    data = screen()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    terms = flow[2]["BranchLogic"]["0"]
    for i in range(2, 5):
        flow[0]["EmbeddedData"][i]["VariableType"] = "String"
        terms[str(i)]["LeftOperand"] += "\u200e"
    terms["0"]["RightOperand"] = "1"
    terms["1"].update(Operator="NotEqualTo", RightOperand="0")
    return data


@pytest.mark.parametrize("source_screen", [screen, provider_screen, string_screen])
def test_compound_screen_routes_each_signal_and_stops_on_missing_inputs(tmp_path, source_screen):
    result = import_qsf(source_screen())
    assert {r.feature for r in result.diagnostics} == (
        {"ResponseQuality", "SurveyOptions"} if source_screen == provider_screen else {"ResponseQuality"}
    )
    assert result.scenario_list is None
    assert result.response_quality_fields == list(VALID)
    assert result.humanize_schema["survey"]["response_quality_fields"] == list(VALID)
    assert result.assignments[0]["kind"] == "response_quality_input"
    path = str(tmp_path / "screen.ep")
    result.survey.save(path)
    survey = Survey.load(path)
    rows = [VALID, dict(VALID, Q_BallotBoxStuffing=True), dict(VALID, Q_RelevantIDDuplicate=True),
            dict(VALID, Q_RecaptchaScore=0.5), dict(VALID, Q_RelevantIDDuplicateScore=75),
            dict(VALID, Q_RelevantIDFraudScore=30), {}, dict(VALID, Q_RecaptchaScore="0.9"),
            dict(VALID, Q_RelevantIDDuplicate=0), dict(VALID, Q_RelevantIDFraudScore=None)]
    answers = survey.by(ScenarioList([Scenario(dict(row, ix=i)) for i, row in enumerate(rows)])).by(
        Model("test", canned_response="ok")
    ).run(cache=False, disable_remote_inference=True, disable_remote_cache=True,
          progress_bar=False, stop_on_exceptions=True)
    assert len(answers) == len(rows)
    for r in answers:
        index = r.scenario["ix"]
        assert r.answer.get("entry") == ("ok" if index < 6 else None)
        assert r.answer.get("followup") == ("ok" if 0 < index < 6 else None)
        assert r.answer.get("end") == ("ok" if index < 6 else None)


def test_disabled_option_does_not_supply_undeclared_score():
    data = provider_screen()
    data["SurveyElements"][0]["Payload"]["RecaptchaV3"] = "false"
    result = import_qsf(data)
    assert "Q_RecaptchaScore" not in result.response_quality_fields
    assert any(d.feature == "BranchLogic" for d in result.diagnostics)


@pytest.mark.parametrize("variant", ["collision", "case", "equality", "two_marks", "hidden"])
def test_string_score_requires_unambiguous_ordered_test(variant):
    data = string_screen()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    term = flow[2]["BranchLogic"]["0"]["2"]
    if variant == "collision":
        flow[0]["EmbeddedData"].append(dict(Type="Custom", Field=term["LeftOperand"], Value="0"))
    elif variant == "case":
        term["LeftOperand"] = term["LeftOperand"].lower()
    elif variant == "equality":
        term["Operator"] = "EqualTo"
    elif variant == "two_marks":
        term["LeftOperand"] += "\u200e"
    else:
        term["_HiddenExpression"] = True
    result = import_qsf(data)
    assert "Q_RecaptchaScore" not in result.response_quality_fields
    assert any(d.feature == "BranchLogic" for d in result.diagnostics)


@pytest.mark.parametrize("variant", [
    "undeclared", "hidden", "rewritten", "case_collision", "late", "wrong_type",
    "unknown", "comparison", "ambiguous_flag", "bad_threshold",
])
def test_ambiguous_quality_sources_remain_under_review(variant):
    data = screen()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    fields = flow[0]["EmbeddedData"]
    tests = flow[2]["BranchLogic"]["0"]
    if variant == "undeclared":
        fields.pop(0)
    elif variant == "hidden":
        fields[0]["DataVisibility"] = "Private"
    elif variant in ("rewritten", "case_collision"):
        key = fields[0]["Field"]
        fields.append(dict(Type="Custom", Field=key if variant == "rewritten" else key.lower(), Value="1"))
    elif variant == "late":
        flow.append(flow.pop(0))
    elif variant == "wrong_type":
        fields[2]["VariableType"] = "Nominal"
    elif variant == "unknown":
        tests["0"]["LeftOperand"] = fields[0]["Field"] = "Q_Other"
    elif variant == "comparison":
        tests["0"]["Operator"] = "GreaterThan"
    elif variant == "ambiguous_flag":
        tests["0"]["RightOperand"] = "yes"
    elif variant == "bad_threshold":
        tests["2"]["RightOperand"] = "0 or True"
    assert any(d.feature == "BranchLogic" for d in import_qsf(data).diagnostics)


@pytest.mark.parametrize("key,value", [
    ("Q_RecaptchaScore", True), ("Q_RecaptchaScore", 1.1),
    ("Q_RelevantIDDuplicate", "False"), ("Q_BallotBoxStuffing", 0),
    ("Q_RelevantIDDuplicateScore", -1), ("Q_RelevantIDFraudScore", float("nan")),
    ("Q_RelevantIDFraudScore", float("inf")), ("other", 1),
])
def test_provider_rejects_invalid_inputs(key, value):
    assert not quality_value_valid(key, value)


def test_quality_fields_must_be_known_and_distinct():
    for fields in (["unknown"], ["Q_RecaptchaScore"] * 2):
        with pytest.raises(ValueError):
            SurveyHumanizeSchema(response_quality_fields=fields)
    with pytest.raises(ValueError):
        SurveyHumanizeSchema(response_quality_fields=["Q_RecaptchaScore"], country_code_field="Q_RecaptchaScore")
