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
