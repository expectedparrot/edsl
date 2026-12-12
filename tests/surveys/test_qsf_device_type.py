import pytest

from edsl import Survey
from edsl.coop.coop_humanize_schema import validate_humanize_schema
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_import import instrument


def device_survey(device="mobile", operator="Is"):
    data = instrument()
    blocks = data["SurveyElements"][2]["Payload"]
    blocks[0]["BlockElements"] = [{"Type": "Question", "QuestionID": "QID1"}]
    blocks.append({"ID": "BL_2", "BlockElements": [{"Type": "Question", "QuestionID": "QID2"}]})
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    flow[:] = [
        {"Type": "Branch", "FlowID": "FL_device", "BranchLogic": {
            "Type": "BooleanExpression", "0": {"Type": "If", "0": {
                "Type": "Expression", "LogicType": "DeviceType", "LeftOperand": device, "Operator": operator,
            }},
        }, "Flow": [flow[0]]},
        {"Type": "Standard", "ID": "BL_2", "FlowID": "FL_follow"},
    ]
    return data


@pytest.mark.parametrize("device,operator", [("Mobile", "Is"), ("ipad", "IsNot")])
def test_device_branch_in_saved_package(tmp_path, device, operator):
    report = import_qsf(device_survey(device, operator))
    path = tmp_path / "device.ep"
    report.survey.git.save(path)
    survey = Survey.git.load(path, sync_coop=False)
    field = report.humanize_schema["survey"]["device_types_field"]
    validate_humanize_schema(survey, report.humanize_schema)
    rule, = survey.rule_collection.non_default_rules
    for types in ([], ["mobile", "iphone"], ["mobile", "ipad"]):
        matches = device.lower() in types
        assert rule.evaluate({"scenario." + field: types}) == (not matches if operator == "Is" else matches)
    for unknown in ({}, {"scenario." + field: None}, {"scenario." + field: "mobile"}):
        assert rule.evaluate(unknown)


def test_device_field_preserves_authored_name():
    data = device_survey()
    data["SurveyElements"][-1]["Payload"]["Flow"].insert(0, {
        "Type": "EmbeddedData", "FlowID": "FL_seed", "EmbeddedData": [
            {"Field": "qsf_device_types", "Type": "Custom", "Value": "study label"}
        ],
    })
    assert import_qsf(data).device_types_field == "qsf_device_types_2"


def test_unknown_device_operand_stays_in_review():
    report = import_qsf(device_survey("other-appliance"))
    assert report.device_types_field is None
    assert any(d.feature == "BranchLogic" for d in report.diagnostics)
