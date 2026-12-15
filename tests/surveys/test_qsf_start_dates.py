"""Calendar input is stable per attempt and explicit for model runs."""

from datetime import datetime, timezone
import json

import pytest

from edsl import Survey
from edsl.coop.coop_humanize_schema import validate_humanize_schema, HumanizeSchemaValidationError
from edsl.coop.start_date import StartDate
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument
from tests.test_cli_qsf import invoke


def entry_date():
    data = instrument([("today",), ("later",)])
    data["SurveyEntry"]["SurveyLanguage"] = "EN"
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    for i, op in enumerate(("Contains", "DoesNotContain")):
        test = dict(Type="Expression", LogicType="EmbeddedField", LeftOperand="Day",
                    Operator=op, RightOperand="Friday")
        logic = {"Type": "BooleanExpression", "0": {"Type": "If", "0": test}}
        flow[i] = dict(Type="Branch", FlowID=f"FL_day{i}", BranchLogic=logic, Flow=[flow[i]])
    field = dict(Type="Custom", Field="Day", VariableType="String", Value="${date://CurrentDate/DM}")
    flow.insert(0, dict(Type="EmbeddedData", FlowID="FL_date", EmbeddedData=[field]))
    return data, flow, field


def test_date_uses_local_calendar_without_process_locale():
    start = datetime(2026, 1, 3, 1, tzinfo=timezone.utc)
    assert StartDate(field="day").value_at(start) == "2026-01-03"
    assert StartDate(field="day", format="weekday").value_at(start) == "Saturday"
    clock = StartDate(field="day", format="weekday_month_day", time_zone="America/New_York")
    assert clock.value_at(start) == "Friday, January 2"
    with pytest.raises(ValueError, match="include a time zone"):
        clock.value_at(start.replace(tzinfo=None))
    with pytest.raises(ValueError, match="IANA"):
        StartDate(field="day", time_zone="Invalid/Zone")


def test_saved_date_branches_and_missing_input_stop():
    data, _, _ = entry_date()
    report = import_qsf(data)
    survey = Survey.from_dict(report.as_survey(strict=True).to_dict())
    schema = report.humanize_schema
    validate_humanize_schema(survey, schema)
    assert schema["survey"]["start_date"] == dict(field="qsf_start_date", time_zone="UTC",
                                                  format="weekday_month_day")
    for value, expected in [("Friday, May 1", "today"), ("Saturday, May 2", "later"), (None, None)]:
        inputs = {"scenario": {"qsf_start_date": value} if value else {}}
        answer = survey["qsf_Day"].answer_question_directly(inputs)["answer"]
        dest = survey.next_question("qsf_Day", {"qsf_Day": answer})
        assert getattr(dest, "question_name", None) == expected
    assert survey.next_question("today", {"qsf_Day": "Friday, May 1"}) not in survey.questions
    schema["survey"]["elapsed_seconds_field"] = "qsf_start_date"
    with pytest.raises(HumanizeSchemaValidationError, match="own scenario field"):
        validate_humanize_schema(survey, schema)


@pytest.mark.parametrize("change", ["later", "locale", "duplicate", "extra"])
def test_start_date_cannot_replace_later_or_ambiguous_writes(change):
    data, flow, field = entry_date()
    if change == "later":
        flow.insert(0, flow[1]["Flow"].pop())
    elif change == "locale":
        data["SurveyEntry"]["SurveyLanguage"] = "FR"
    elif change == "duplicate":
        flow.append(dict(flow[0], FlowID="FL_again"))
    else:
        field["Value"] += "?locale=FR"
    report = import_qsf(data)
    assert report.start_date is None
    assert any(d.feature == "BranchLogic" for d in report.diagnostics)


def test_cli_exposes_calendar_settings(tmp_path):
    path = tmp_path / "input.qsf"
    path.write_text(json.dumps(entry_date()[0]))
    result, envelope = invoke(path, tmp_path / "out.ep", "--time-zone", "America/New_York")
    assert result.exit_code == 0, result.output
    data = envelope["data"]
    assert data["start_date"]["time_zone"] == "America/New_York"
    assert data["start_date_guide"].endswith("references/start-date.md")
    assert json.loads(open(data["report"]["path"]).read())["start_date"] == data["start_date"]
