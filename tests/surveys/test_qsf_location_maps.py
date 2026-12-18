"""US region and metro unions use a pinned Boolean for a whole attempt."""

import json
from copy import deepcopy

import pytest

from edsl import Survey
from edsl.coop.coop_humanize_schema import SurveyHumanizeSchema, validate_humanize_schema
from edsl.coop.location_map import LocationMap
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_device_type import device_survey


def map_source(operator="IsNot", selection=None):
    data = device_survey("LocationMap", operator)
    term = data["SurveyElements"][-1]["Payload"]["Flow"][0]["BranchLogic"]["0"]["0"]
    if selection is None:
        selection = {"NorthAmerica": {"US": {"RG|OR": {}, "MET|511": {}, "RG|WA": {}}}}
    term.update(LogicType="GeoIP", Location=json.dumps(selection))
    return data, term


@pytest.mark.parametrize("op", ["Is", "IsNot"])
def test_state_or_metro_on_reopened_survey(tmp_path, op):
    report = import_qsf(map_source(op)[0])
    assert not any(d.feature == "BranchLogic" for d in report.diagnostics)
    path = tmp_path / "map.ep"
    report.survey.git.save(path)
    survey = Survey.git.load(path, sync_coop=False)
    validate_humanize_schema(survey, report.humanize_schema)
    config, = report.humanize_schema["survey"]["location_maps"]
    area = LocationMap.model_validate(config)
    assert area.regions == ["OR", "WA"] and area.metro_codes == ["511"]
    assert report.country_code_field is None
    field = "scenario." + area.field
    skip, = survey.rule_collection.non_default_rules
    for inputs, expected in [
        (("US", "OR"), True), (("US", "WA", "999"), True),
        (("US", "DC", "511"), True), (("US", None, "511"), True),
        (("FR", None, None), False), (("CA", "WA", "511"), False),
        (("US", "CA", "807"), False), (("US", "DC"), None),
        (("US", None, "807"), None), (("US", "QQ", "807"), None),
        (("XX", "OR", "511"), None), ((None,), None),
    ]:
        result = area.matches(*inputs)
        assert result is expected
        assert skip.evaluate({field: result}) == (expected is None or expected != (op == "Is"))
    for invalid in (0, 1, "true", "false", [], "US"):
        assert skip.evaluate({field: invalid})
    assert skip.evaluate({})


@pytest.mark.parametrize("bad", [
    "not JSON", "{}", '{"NorthAmerica":{"US":{"RG|CA":{},"RG|CA":{}}}}',
    '{"NorthAmerica":{"US":{"RG|CA":{},"MET|":{}}}}',
    '{"NorthAmerica":{"US":{"RG|ZZ":{}}}}', '{"NorthAmerica":{"US":{"RG|CA":{"city":{}}}}}',
    '{"NorthAmerica":{"US":{"RG|CA":{}},"CA":{}}}', '{"NorthAmerica":{"US":{}}}',
    '{"NorthAmerica":{"US":{"MET|1234":{}}}}', '{"NorthAmerica":{"US":{"RG|CA":[]}}}',
    '{"Europe":{}}', "[]", None,
])
def test_malformed_map_remains_a_routing_finding(bad):
    data, term = map_source()
    term["Location"] = bad
    report = import_qsf(data)
    assert not report.location_maps
    assert any(d.feature == "BranchLogic" for d in report.diagnostics)


def test_equal_maps_share_a_field_and_different_areas_do_not():
    data, _ = map_source()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    for n in (1, 2):
        branch = deepcopy(flow[0])
        branch["FlowID"] = f"FL_extra{n}"
        branch["Flow"][0]["FlowID"] = f"FL_visit{n}"
        term = branch["BranchLogic"]["0"]["0"]
        term["Operator"] = "Is"
        if n == 2:
            term["Location"] = json.dumps({"NorthAmerica": {"US": {"RG|UT": {}}}})
        flow.insert(-1, branch)
    flow.insert(0, dict(Type="EmbeddedData", FlowID="FL_other", EmbeddedData=[
        dict(Field="qsf_location_match", Type="Custom", Value="label")
    ]))
    report = import_qsf(data)
    assert [a["field"] for a in report.location_maps] == ["qsf_location_match_2", "qsf_location_match_3"]


def test_schema_and_unknown_input_policy():
    region = dict(field="match", country="US", regions=["TX"])
    metro = dict(field="metro", country="US", metro_codes=["511"])
    assert LocationMap(**region).matches("US", "CA") is False
    assert LocationMap(**metro).matches("US", None, "511") is True
    for override in (
        {"regions": []}, {"regions": ["TX", "TX"]}, {"country": "FR"},
        {"metro_codes": ["0"]}, {"field": "bad field"}, {"region": "WA"},
    ):
        with pytest.raises(ValueError):
            LocationMap(**(region | override))
    with pytest.raises(ValueError, match="own scenario field"):
        SurveyHumanizeSchema(location_maps=[region, region])
    with pytest.raises(ValueError, match="own scenario field"):
        SurveyHumanizeSchema(location_maps=[region], country_code_field="match")


def test_scenario_used_only_for_branch_controls_real_local_interviews():
    from edsl import Model, Scenario, ScenarioList

    report = import_qsf(map_source()[0])
    field = report.location_maps[0]["field"]
    survey = Survey.from_dict(report.survey.to_dict())
    interviews = survey.by(ScenarioList([Scenario({field: b}) for b in (True, False)]))
    result = interviews.by(Model("test", canned_response="Oui")).run(
        cache=False, disable_remote_cache=True, disable_remote_inference=True,
        progress_bar=False, stop_on_exceptions=True,
    )
    assert {r.scenario[field]: r.answer.get("consent") for r in result} == {True: None, False: "Oui"}


def test_unresolved_conjunction_does_not_request_location():
    data, _ = map_source()
    branch = data["SurveyElements"][-1]["Payload"]["Flow"][0]
    branch["BranchLogic"]["0"]["1"] = dict(
        Type="Expression", LogicType="Other", LeftOperand="missing", Conjunction="And",
    )
    report = import_qsf(data)
    assert any(d.feature == "BranchLogic" for d in report.diagnostics)
    assert not report.location_maps
