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


def display_condition(device="mobile", operator="Is"):
    return device_survey(device, operator)["SurveyElements"][-1]["Payload"]["Flow"][0]["BranchLogic"]


@pytest.mark.parametrize("capture", ["metadata", "timing"])
@pytest.mark.parametrize("operator", ["Is", "IsNot"])
def test_device_visibility_precedes_page_measurements(capture, operator):
    from tests.surveys.test_qsf_browser_metadata import instrument as browser
    from tests.surveys.test_qsf_page_timers import source as timed

    data, _, _ = browser() if capture == "metadata" else timed()
    data["SurveyElements"][0]["Payload"]["DisplayLogic"] = display_condition("Mobile", operator)
    report = import_qsf(data)
    receipt, = report.browser_metadata if capture == "metadata" else report.page_timers
    assert receipt["skip_if_empty"] and "reason" not in receipt
    survey = Survey.from_dict(report.survey.to_dict())
    validate_humanize_schema(survey, report.humanize_schema)
    field = report.humanize_schema["survey"]["device_types_field"]
    rule, = survey.rule_collection.non_default_rules
    assert rule.before_rule and survey.question_names[rule.current_q] == "feedback"
    for categories in (["mobile", "android"], [], None, "mobile", {}):
        visible = isinstance(categories, list) and ("mobile" in categories) == (operator == "Is")
        assert rule.evaluate({"scenario." + field: categories}) == (not visible)
    assert rule.evaluate({})


@pytest.mark.parametrize("change", [
    {"LeftOperand": "unsupported"}, {"RightOperand": "other"}, {"Operator": "Contains"},
])
def test_malformed_device_display_cannot_authorize_capture(change):
    from tests.surveys.test_qsf_browser_metadata import instrument as browser

    data, _, _ = browser()
    logic = display_condition()
    logic["0"]["0"].update(change)
    data["SurveyElements"][0]["Payload"]["DisplayLogic"] = logic
    report = import_qsf(data)
    assert not report.device_types_field
    assert "reason" in report.browser_metadata[0]
    assert any(d.feature == "DisplayLogic" for d in report.diagnostics)


def test_cli_exposes_shared_device_field(tmp_path):
    import json
    from tests.test_cli_qsf import invoke

    data = device_survey()
    data["SurveyElements"][0]["Payload"]["DisplayLogic"] = display_condition("ipad", "IsNot")
    source = tmp_path / "example.qsf"
    source.write_text(json.dumps(data))
    output = tmp_path / "report.json"
    result, payload = invoke(source, tmp_path / "device.ep", "--report", str(output))
    assert result.exit_code == 0, result.output
    field = payload["data"]["device_types_field"]
    assert field == "qsf_device_types" == json.loads(output.read_text())["device_types_field"]
    report = import_qsf(data)
    rules = report.survey.rule_collection.non_default_rules
    assert len(rules) == 2 and all(f"scenario.{field}" in rule.expression for rule in rules)
