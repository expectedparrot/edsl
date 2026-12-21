"""Rules read the recorded page duration only after an eligible submission."""

import pytest

from edsl import Survey
from edsl.coop.coop_humanize_schema import validate_humanize_schema
from edsl.coop.exceptions import HumanizeSchemaValidationError
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument, randomizer
from tests.surveys.test_qsf_stratified_allocation import branch


def timed_gate(placement="display"):
    data = instrument([["read", "timer"], ["detail"], ["finish"]])
    elements = data["SurveyElements"]
    elements[1]["Payload"].update(
        QuestionType="Timing",
        Selector="PageTimer",
        Choices={"9": {"Display": "Page Submit"}, "3": {"Display": "Click Count"}},
        Configuration={},
    )
    flow = elements[-1]["Payload"]["Flow"]
    gate = branch("QIDtimer", 9, [flow[1]], "FL_gate")
    test = gate["BranchLogic"]["0"]["0"]
    test.update(
        ChoiceLocator="q://QIDtimer/ChoiceNumericEntryValue/9",
        Operator="GreaterThan",
        RightOperand="1.5",
    )
    if placement == "display":
        elements[2]["Payload"]["DisplayLogic"] = gate["BranchLogic"]
    else:
        flow[1] = gate
    return data, test


@pytest.mark.parametrize("placement", ["display", "branch"])
@pytest.mark.parametrize(
    "operator, expected",
    [
        ("GreaterThan", (False, False, True)),
        ("GreaterThanOrEqual", (False, True, True)),
        ("LessThan", (True, False, False)),
        ("LessThanOrEqual", (True, True, False)),
    ],
)
def test_page_submit_as_rule_input(tmp_path, placement, operator, expected):
    data, test = timed_gate(placement)
    test["Operator"] = operator
    report = import_qsf(data)
    schema = report.humanize_schema
    validate_humanize_schema(report.survey, schema)
    (timer,) = schema["survey"]["page_timers"]
    field = "scenario." + timer["page_submit_field"]
    assert timer["source"]["choice_ids"]["page_submit"] == "9"
    path = tmp_path / "gate.ep"
    report.survey.git.save(path)
    survey = Survey.git.load(path, sync_coop=False)
    for seconds, show in zip((None, 0, 1.5, 1.501), (False, *expected)):
        inputs = {} if seconds is None else {field: seconds}
        page = survey.next_group(timer["page"]["group"], inputs)
        assert page["question_names"] == (["detail"] if show else ["finish"])


@pytest.mark.parametrize(
    "cause", ["sibling", "repeat", "future", "metric", "threshold", "locator"]
)
def test_unresolved_timer_predicate_never_invents_a_measurement(cause):
    data, test = timed_gate()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    if cause == "sibling":
        flow[:2] = [randomizer(flow[:2])]
    elif cause == "repeat":
        flow.append(dict(flow[0], FlowID="FL_repeat"))
    elif cause == "future":
        flow[:2] = reversed(flow[:2])
    elif cause == "metric":
        test["ChoiceLocator"] = "q://QIDtimer/ChoiceNumericEntryValue/3"
    elif cause == "threshold":
        test["RightOperand"] = "0 or True"
    elif cause == "locator":
        test["QuestionIDFromLocator"] = "QIDother"
    report = import_qsf(data)
    assert any(d.feature == "DisplayLogic" for d in report.diagnostics)
    assert not any(
        row.get("timer", {}).get("page_submit_field") for row in report.page_timers
    )


def test_page_submit_routing_field_requires_metric_and_distinct_name():
    report = import_qsf(timed_gate()[0])
    schema = report.humanize_schema
    (timer,) = schema["survey"]["page_timers"]
    schema["survey"]["device_types_field"] = timer["page_submit_field"]
    with pytest.raises(HumanizeSchemaValidationError, match="routing field"):
        validate_humanize_schema(report.survey, schema)
    del schema["survey"]["device_types_field"]
    timer["metrics"] = ["click_count"]
    with pytest.raises(HumanizeSchemaValidationError, match="page_submit metric"):
        validate_humanize_schema(report.survey, schema)


@pytest.mark.parametrize("placement", ["display", "branch"])
@pytest.mark.parametrize("key,metric", [("3", "click_count"), ("9", "page_submit")])
def test_timer_presence_accepts_a_submitted_zero_only(placement, key, metric):
    data, test = timed_gate(placement)
    test.pop("RightOperand")
    test.update(Operator="NotEmpty", ChoiceLocator=f"q://QIDtimer/ChoiceNumericEntryValue/{key}")
    report = import_qsf(data)
    record, = report.page_timers
    assert record["presence_metrics"] == [metric]
    timer, = report.humanize_schema["survey"]["page_timers"]
    field = "scenario." + timer["page_submit_field"]
    survey = Survey.from_dict(report.survey.to_dict())
    for values, expected in [({}, "finish"), ({field: 0}, "detail"), ({field: 1.2}, "detail")]:
        assert survey.next_group(timer["page"]["group"], values)["question_names"] == [expected]


@pytest.mark.parametrize("fault", ["first", "no_time", "repeat", "wrong_id", "value", "future"])
def test_incomplete_timer_cannot_prove_presence(fault):
    data, test = timed_gate("branch")
    test.update(Operator="NotEmpty", ChoiceLocator="q://QIDtimer/ChoiceNumericEntryValue/3")
    if fault != "value":
        test.pop("RightOperand")
    choices = data["SurveyElements"][1]["Payload"]["Choices"]
    if fault == "first":
        choices["3"]["Display"] = "First Click"
    elif fault == "no_time":
        del choices["9"]
    elif fault == "repeat":
        choices["4"] = choices["3"].copy()
    elif fault == "wrong_id":
        test["LeftOperand"] = "q://QIDtimer/ChoiceNumericEntryValue/9"
    elif fault == "future":
        flow = data["SurveyElements"][-1]["Payload"]["Flow"]
        flow[:2] = reversed(flow[:2])
    report = import_qsf(data)
    assert not any(row.get("presence_metrics") for row in report.page_timers)
    assert any(d.feature == "BranchLogic" for d in report.diagnostics)
