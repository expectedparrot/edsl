import pytest

from edsl import Survey
from edsl.coop.coop_humanize_schema import SurveyHumanizeSchema, validate_humanize_schema
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_device_type import device_survey


def country_survey(value="US", operator="NotEqualTo", operand="loc://CountryCode", **extra):
    data = device_survey(operand, operator)
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    flow[0]["BranchLogic"]["0"]["0"].update(LogicType="GeoIP", RightOperand=value, **extra)
    return data


@pytest.mark.parametrize("operand,value,operator,inside,outside,unknown", [
    ("CountryCode", "US", "NotEqualTo", False, True, False),
    ("CountryName", "United States", "EqualTo", True, False, False),
    ("CountryName", "France", "NotEqualTo", True, False, False),
    ("CountryCode", "", "EqualTo", False, False, True),
    ("CountryCode", "", "NotEqualTo", True, True, False),
])
def test_country_routing(tmp_path, operand, value, operator, inside, outside, unknown):
    report = import_qsf(country_survey(value, operator, "loc://" + operand))
    path = tmp_path / "country.ep"
    report.survey.git.save(path)
    survey = Survey.git.load(path, sync_coop=False)
    validate_humanize_schema(survey, report.humanize_schema)
    field = "scenario." + report.humanize_schema["survey"]["country_code_field"]
    rule, = survey.rule_collection.non_default_rules
    assert rule.evaluate({field: "US"}) == (not inside)
    assert rule.evaluate({field: "fr"}) == (not outside)
    assert rule.evaluate({}) == (not unknown)
    for invalid in (None, "", "XX", "ZZ", "T1", " S", [], "US' or True"):
        assert rule.evaluate({field: invalid}) == (not unknown)


@pytest.mark.parametrize("kwargs", [
    {"value": "REPLACELATER"}, {"value": "XX"}, {"operator": "Contains"},
    {"operand": "LocationMap"}, {"Location": "region"}, {"value": None},
    {"operand": "loc://CountryName", "value": "unknown"},
])
def test_unsupported_country_stays_in_review(kwargs):
    report = import_qsf(country_survey(**kwargs))
    assert report.country_code_field is None
    assert any(d.feature == "BranchLogic" for d in report.diagnostics)


def test_reserved_country_name():
    data = country_survey()
    data["SurveyElements"][-1]["Payload"]["Flow"].insert(0, {
        "Type": "EmbeddedData", "FlowID": "FL_seed", "EmbeddedData": [
            {"Field": "qsf_country_code", "Type": "Custom", "Value": "study label"}
        ],
    })
    assert import_qsf(data).country_code_field == "qsf_country_code_2"
    with pytest.raises(ValueError, match="own scenario field"):
        SurveyHumanizeSchema(country_code_field="code", device_types_field="code")


def country_alias(operand="CountryName", value="United States", operator="NotEqualTo"):
    data = country_survey(value, operator, "residence", _HiddenExpression=False)
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    flow[0]["BranchLogic"]["0"]["0"]["LogicType"] = "EmbeddedField"
    flow.insert(0, {
        "Type": "EmbeddedData", "FlowID": "FL_alias", "EmbeddedData": [
            {"Field": "residence", "Type": "Custom", "VariableType": "String",
             "Value": "${loc://" + operand + "}"},
        ],
    })
    return data


@pytest.mark.parametrize("operand,value,op,expected", [
    ("CountryName", "United States", "NotEqualTo", [True, False, True]),
    ("CountryName", "France", "EqualTo", [True, False, True]),
    ("CountryCode", "US", "EqualTo", [False, True, True]),
    ("CountryCode", "", "EqualTo", [True, True, False]),
])
def test_alias_uses_country_provider_for_branch_only(operand, value, op, expected):
    data = country_alias(operand, value, op)
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    flow[0]["EmbeddedData"].append({"Field": "region", "Type": "Custom", "Value": "${loc://Region}"})
    report = import_qsf(data)
    assert report.country_branch_fields == {"residence": "loc://" + operand}
    assert not any(d.feature == "BranchLogic" for d in report.diagnostics)
    assert any(d.feature == "EmbeddedData" for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    field = "scenario." + report.humanize_schema["survey"]["country_code_field"]
    rule, = survey.rule_collection.non_default_rules
    assert [rule.evaluate({field: c, "scenario.residence": "US"}) for c in ("US", "FR", "")] == expected


@pytest.mark.parametrize("case", [
    "late", "rewrite", "case_collision", "hidden", "conditional", "format", "unknown", "type",
])
def test_unresolved_country_alias_does_not_enable_provider(case):
    data = country_alias()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    declaration, branch, _ = flow
    entry = declaration["EmbeddedData"][0]
    test = branch["BranchLogic"]["0"]["0"]
    if case == "late":
        flow[0], flow[1] = flow[1], flow[0]
    elif case in ("rewrite", "case_collision"):
        flow.append(dict(declaration, FlowID="FL_again", EmbeddedData=[
            dict(entry, Field="residence" if case == "rewrite" else "Residence")
        ]))
    elif case == "hidden":
        test["_HiddenExpression"] = True
    elif case == "conditional":
        flow[0] = dict(branch, FlowID="FL_guard", Flow=[declaration])
    elif case == "format":
        entry["Value"] += "!"
    elif case == "unknown":
        test["RightOperand"] = "unknown"
    else:
        entry["VariableType"] = "Number"
    report = import_qsf(data)
    assert report.country_code_field is None
    assert report.country_branch_fields == {}
    assert any(d.feature == "BranchLogic" for d in report.diagnostics)


@pytest.mark.parametrize("operator,positive", [("Contains", True), ("DoesNotContain", False)])
@pytest.mark.parametrize("display", [True, False])
def test_country_name_check_uses_only_a_pinned_bool(operator, positive, display):
    data = country_survey("United States", operator, "loc://CountryName")
    if display:
        elements = data["SurveyElements"]
        flow = elements[-1]["Payload"]["Flow"]
        elements[1]["Payload"]["DisplayLogic"] = flow[0]["BranchLogic"]
        flow[0] = flow[0]["Flow"][0]
    report = import_qsf(data)
    check, = report.humanize_schema["survey"]["country_name_checks"]
    assert report.country_code_field is None
    saved = Survey.from_dict(report.survey.to_dict())
    validate_humanize_schema(saved, report.humanize_schema)
    rule, = saved.rule_collection.non_default_rules
    key = "scenario." + check["field"]
    for value in (True, False, "", 1, None, "False", "United States"):
        assert bool(rule.evaluate({key: value})) == (value is not positive)
    assert rule.evaluate({})


def test_name_fragments_reject_ambiguous_or_dynamic_input():
    from edsl.coop.location_map import CountryNameCheck

    test = CountryNameCheck(field="match", contains="United States")
    assert test.matches("United States of America") is True
    assert test.matches("Canada") is False
    assert test.matches("united states") is False
    for label in (None, False, "US", "unknown", "", "Canada\n"):
        assert test.matches(label) is None
    for value in ("", "REPLACELATER", "  Canada", "${e://Field/name}", "USA\n", "<html>", 42):
        report = import_qsf(country_survey(value, "Contains", "loc://CountryName"))
        assert not report.country_name_checks
        assert any(d.feature == "BranchLogic" for d in report.diagnostics)
    for other in (dict(location_maps=[dict(field="match", country="US", regions=["ME"])]),
                  dict(country_code_field="match")):
        with pytest.raises(ValueError, match="own scenario field"):
            SurveyHumanizeSchema(country_name_checks=[test], **other)


def test_name_fragment_alias_uses_provider_and_reserves_field():
    data = country_alias(operator="DoesNotContain")
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    flow[0]["EmbeddedData"].append({"Field": "qsf_country_name_match", "Type": "Custom", "Value": "label"})
    report = import_qsf(data)
    assert report.country_branch_fields == {"residence": "loc://CountryName"}
    assert report.country_name_checks == [dict(field="qsf_country_name_match_2", contains="United States")]


def test_country_display_compiles_exact_country_labels_to_known_codes():
    data = country_survey("United States", "NotEqualTo", "loc://CountryName")
    elems = data["SurveyElements"]
    flow = elems[-1]["Payload"]["Flow"]
    elems[1]["Payload"]["DisplayLogic"] = flow[0]["BranchLogic"]
    flow[0] = flow[0]["Flow"][0]
    report = import_qsf(data)
    assert not report.country_name_checks
    field = "scenario." + report.humanize_schema["survey"]["country_code_field"]
    rule, = report.survey.rule_collection.non_default_rules
    assert rule.evaluate({field: "US"}) and not rule.evaluate({field: "CA"})
    assert rule.evaluate({field: ""})


def test_unresolved_country_conjunction_does_not_request_a_provider():
    data = country_survey("United States", "DoesNotContain", "loc://CountryName")
    branch = data["SurveyElements"][-1]["Payload"]["Flow"][0]
    branch["BranchLogic"]["0"]["1"] = dict(
        Type="Expression", LogicType="Other", LeftOperand="missing", Conjunction="And",
    )
    report = import_qsf(data)
    assert any(d.feature == "BranchLogic" for d in report.diagnostics)
    assert not report.country_name_checks


def test_provider_result_drives_a_local_interview():
    from edsl import Model, Scenario, ScenarioList
    from edsl.coop.location_map import CountryNameCheck

    report = import_qsf(country_survey("United States", "DoesNotContain", "loc://CountryName"))
    check = CountryNameCheck(**report.country_name_checks[0])
    survey = Survey.from_dict(report.survey.to_dict())
    inputs = ScenarioList([Scenario({check.field: check.matches(label)})
                           for label in ("Canada", "United States of America")])
    result = survey.by(inputs).by(Model("test", canned_response="Oui")).run(
        cache=False, disable_remote_cache=True, disable_remote_inference=True,
        progress_bar=False, stop_on_exceptions=True,
    )
    assert {r.scenario[check.field]: r.answer.get("consent") for r in result} == {True: None, False: "Oui"}


def country_exit():
    data = country_survey("REPLACELATER", "EqualTo")
    data["SurveyEntry"]["SurveyID"] = "SV_test"
    branch = data["SurveyElements"][-1]["Payload"]["Flow"][0]
    branch["Flow"] = [{"Type": "EndSurvey", "FlowID": "FL_exit", "EndingType": "Default"}]
    return data


def test_impossible_exit_and_author_correction(tmp_path):
    import json
    from tests.test_cli_qsf import invoke
    from edsl.interop.qsf.country import COUNTRY_CODES

    data = country_exit()
    path = tmp_path / "exit.qsf"
    path.write_text(json.dumps(data))
    result, draft = invoke(path, tmp_path / "draft.ep")
    assert result.exit_code == 0, result.output
    mapping = draft["data"]["country_code_replacements"]
    report = import_qsf(data)
    assert report.country_code_field is None
    assert mapping == report.country_code_replacements == {
        "FL_device": dict(survey_id="SV_test", end_flow_id="FL_exit",
                          literal="REPLACELATER", replacement_code=None)
    }
    assert [d.feature for d in report.diagnostics] == ["UnreachableCountryExit"]
    assert report.flow_endings[0]["flow_id"] == "FL_exit"
    assert report.flow_endings[0]["skip_if"] == "not (False)"
    result, _ = invoke(path, tmp_path / "strict.ep", "--strict")
    assert result.exit_code != 0

    mapping["FL_device"]["replacement_code"] = "FR"
    settings = tmp_path / "confirmed.json"
    settings.write_text(json.dumps(mapping))
    output = tmp_path / "confirmed.ep"
    result, receipt = invoke(path, output, "--strict", "--country-code-replacements", str(settings))
    assert result.exit_code == 0, result.output
    assert receipt["data"]["country_code_replacements"] == mapping
    confirmed = import_qsf(data, country_code_replacements=mapping)
    field = "scenario." + confirmed.country_code_field
    for survey in (Survey.git.load(output, sync_coop=False),
                   Survey.from_qsf(data, country_code_replacements=mapping, strict=True)):
        rule, = [r for r in survey.rule_collection.non_default_rules if r.before_rule]
        for code in (*COUNTRY_CODES, "", None, "REPLACELATER", "fr"):
            assert rule.evaluate({field: code}) == (code not in ("FR", "fr"))
        assert rule.evaluate({})
    assert data == country_exit()


@pytest.mark.parametrize("update", [
    {"survey_id": "SV_other"}, {"literal": "OTHER"}, {"end_flow_id": "FL_other"},
    {"extra": True}, {"replacement_code": "XX"}, {"replacement_code": "us"},
    {"replacement_code": []}, {"replacement_code": None},
])
def test_country_correction_rejects_stale_or_invalid_record(update):
    data = country_exit()
    mapping = import_qsf(data).country_code_replacements
    mapping["FL_device"]["replacement_code"] = "US"
    mapping["FL_device"].update(update)
    with pytest.raises(ValueError, match="replacement_code"):
        import_qsf(data, country_code_replacements=mapping)


@pytest.mark.parametrize("case", [
    "compound", "duplicate", "nested", "operator", "dynamic", "two", "actions", "script",
])
def test_ambiguous_country_exit_remains_untranslated(case):
    data = country_exit()
    mapping = import_qsf(data).country_code_replacements
    mapping["FL_device"]["replacement_code"] = "US"
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    branch = flow[0]
    group = branch["BranchLogic"]["0"]
    if case == "compound":
        group["1"] = dict(group["0"], RightOperand="US", Conjunction="Or")
    elif case == "duplicate":
        flow[1]["FlowID"] = "FL_exit"
    elif case == "nested":
        flow[0] = dict(branch, FlowID="FL_parent", Flow=[branch])
    elif case == "operator":
        group["0"]["Operator"] = "NotEqualTo"
    elif case in ("dynamic", "two"):
        group["0"]["RightOperand"] = "XX" if case == "two" else "${e://Field/code}"
    elif case == "actions":
        branch["Flow"].append(flow.pop())
    else:
        data["SurveyElements"][0]["Payload"]["QuestionJS"] = "alert(1)"
    report = import_qsf(data)
    assert report.country_code_replacements == {}
    assert any(d.feature == "BranchLogic" for d in report.diagnostics)
    with pytest.raises(ValueError):
        import_qsf(data, country_code_replacements=mapping)
