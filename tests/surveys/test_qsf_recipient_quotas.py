"""Automatic quotas that depend on contact columns and submitted numbers."""

import json
import runpy
from types import SimpleNamespace

import pytest
from click.testing import CliRunner

from edsl import Survey
from edsl.__main__ import app
from edsl.coop.coop_humanize_schema import validate_humanize_schema
from edsl.interop.qsf import import_qsf
from edsl.interop.qsf.direct_quotas import DirectQuotaPlan
from tests.surveys.test_qsf_direct_quotas import automatic


def panel_data():
    data = automatic(1, CountQuotas="No")
    root = next(e["Payload"] for e in data["SurveyElements"] if e["Element"] == "FL")
    root["Flow"].insert(0, dict(
        FlowID="FL_panel", Type="EmbeddedData",
        EmbeddedData=[dict(Field=k, Type="Recipient") for k in ("region", "code")],
    ))
    root["Flow"].append(dict(
        FlowID="FL_flags", Type="EmbeddedData",
        EmbeddedData=[
            dict(Field="finished", Type="Custom", Value="yes"),
            dict(Field="bucket", Type="Custom", Value="$e{(${e://Field/code}%17)*3}"),
        ],
    ))
    data["SurveyElements"][-1]["Payload"]["Logic"]["0"]["0"] = dict(
        Type="Expression", LogicType="EmbeddedField", LeftOperand="region",
        Operator="EqualTo", RightOperand="East",
    )
    return data


def test_segment_and_completion_flag_are_both_required(tmp_path):
    data = panel_data()
    row = data["SurveyElements"][-1]["Payload"]["Logic"]["0"]
    row["1"] = dict(row["0"], LeftOperand="finished", RightOperand="yes", Conjunction="And")
    report = import_qsf(data, allocation_scope="panel")
    plan, = report.quotas
    assert plan["checks"][0]["after"] == "qsf_bucket"
    path = tmp_path / "saved.ep"
    report.survey.git.save(path, sync_coop=False)
    saved = Survey.git.load(path, sync_coop=False)
    validate_humanize_schema(saved, report.humanize_schema)
    for value, expected in [("0", "0"), ("0016", "48"), ("17", "0"), ("18", "3"),
                            ("-2", ""), ("2.9", ""), ("", ""), ("{{ 10 }}", "")]:
        code = saved["qsf_code"].answer_question_directly({"scenario": {"code": value}})
        assert saved["qsf_bucket"].answer_question_directly({"qsf_code": code})["answer"] == expected


@pytest.mark.parametrize("change", ["later", "zero_divisor", "same_field", "missing"])
def test_unsupported_calculation_cannot_satisfy_a_quota(change):
    data = panel_data()
    flow = next(e["Payload"] for e in data["SurveyElements"] if e["Element"] == "FL")["Flow"]
    calc = flow[-1]["EmbeddedData"][-1]
    if change == "later":
        flow.append(flow.pop(0))
    elif change == "zero_divisor":
        calc["Value"] = calc["Value"].replace("%17", "%0")
    elif change == "same_field":
        calc["Value"] = calc["Value"].replace("/code", "/finished")
    else:
        flow[0]["EmbeddedData"].pop()
    data["SurveyElements"][-1]["Payload"]["Logic"]["0"]["0"].update(
        LeftOperand="finished", RightOperand="yes"
    )
    report = import_qsf(data, allocation_scope="panel")
    assert any(d.feature == "Quota" for d in report.diagnostics)
    assert not report.survey._state_before_writes


@pytest.mark.parametrize("jump, lower, join, safe", [
    ("LessThan", "18", "And", True),
    ("LessThanOrEqual", "18", "And", False),
    ("LessThanOrEqual", "19", "And", True),
    ("LessThan", "17", "And", False),
    ("LessThan", "18", "Or", False),
])
def test_jump_must_miss_every_age_band(jump, lower, join, safe):
    locator = "q://age/ChoiceTextEntryValue"
    term = dict(Type="Expression", LogicType="Question", QuestionID="age", ChoiceLocator=locator)
    logic = {"Type": "BooleanExpression", "0": {
        "Type": "If", "0": dict(term, Operator="GreaterThanOrEqual", RightOperand=lower),
        "1": dict(term, Operator="LessThanOrEqual", RightOperand="34", Conjunction=join),
    }}
    plan = SimpleNamespace(definitions={"q": {"Logic": logic}})
    rule = dict(ChoiceLocator=locator, Condition=jump, Value="18")
    assert DirectQuotaPlan._disjoint_numeric_skip(plan, ["q"], "age", rule) is safe


def test_cli_locates_and_runs_recipient_guide(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    runner = CliRunner()

    def invoke(*args):
        result = runner.invoke(app, args)
        assert result.exit_code == 0, result.output
        return json.loads(result.output)["data"]

    (tmp_path / "input.qsf").write_text(json.dumps(panel_data()))
    receipt = invoke("surveys", "import-qsf", "input.qsf", "--allocation-scope", "panel",
                     "--output", "imported.ep")
    assert receipt["recipient_inputs"] == {"code": "qsf_code", "region": "qsf_region"}
    assert receipt["recipient_remainders"][0]["field_inputs"] == {"code": "qsf_code"}
    assert receipt["completion_quotas"][0]["checks"][0]["after"] == "qsf_code"
    guide = invoke(*receipt["recipient_quota_guide"].split()[1:])["files"][0]["content"]
    (tmp_path / "guide.py").write_text(guide.split("```python\n")[1].split("```")[0])
    runpy.run_path("guide.py")
    assert invoke("surveys", "show", "panel.ep")["completion_quotas"]
