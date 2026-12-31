"""Multiple assignments in a declaration run in source order."""

from copy import deepcopy
import json

import pytest
from click.testing import CliRunner

from edsl.__main__ import app
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import randomizer
from tests.surveys.test_qsf_ordered_routing_fields import reload_survey
from tests.surveys.test_qsf_piped_contains import source


def test_repeated_declaration_after_a_previous_write(tmp_path):
    data = source()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    later = deepcopy(flow[0])
    later["FlowID"] = "FL_other"
    later["EmbeddedData"] *= 2
    flow.insert(2, later)
    report = import_qsf(data)
    saved = reload_survey(report, tmp_path)
    writes = [p["fields"]["codes"] for p in report.assignments]
    assert len(set(writes)) == 3
    rule, = saved.rule_collection.non_default_rules
    assert writes[-1] + ".answer" in rule.expression
    assert not any(d.feature == "BranchLogic" for d in report.diagnostics)


def declarations(values, *, wrapped=False):
    data = source()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    declaration = flow[0]
    declaration["EmbeddedData"] = [
        dict(Field="codes", Value=value, Type="Custom", VariableType="String") for value in values
    ]
    if wrapped:
        flow[0] = randomizer([declaration], EvenPresentation=True)
    return data, declaration


@pytest.mark.parametrize("wrapped", [True, False])
@pytest.mark.parametrize("values", [
    ["001", "NEW"], ["NEW", "001"], ["001", "001"], ["001", "D'Angelo", "NEW"],
])
def test_only_last_value_reaches_following_rule(tmp_path, wrapped, values):
    data, _ = declarations(values, wrapped=wrapped)
    original = deepcopy(data)
    report = import_qsf(data, allocation_scope="trial")
    assert data == original
    assert not any(d.feature in ("BranchLogic", "Randomizer") or "recipient" in d.message
                   for d in report.diagnostics)
    assert [a["entry_index"] for a in report.assignments] == list(range(len(values)))
    assert all(a["entry_count"] == len(values) and a["flow_id"] == "FL_data" for a in report.assignments)
    names = [a["fields"]["codes"] for a in report.assignments]
    saved = reload_survey(report, tmp_path)
    assert saved.question_names[:len(names)] == names
    assert [saved[n].answer_question_directly({})["answer"] for n in names] == values
    rule, = saved.rule_collection.non_default_rules
    answers = {n: v for n, v in zip(names, values)}
    assert not rule.evaluate({**answers, "code": values[-1]})
    assert rule.evaluate({**answers, "code": "never"})
    if values[0] != values[-1]:
        assert rule.evaluate({**answers, "code": values[0]})


@pytest.mark.parametrize("change", [
    {"Type": "Recipient"}, {"Value": ""}, {"Value": "${e://Field/other}"},
    {"Value": "$e{1+1}"}, {"VariableType": "Scale"}, {"DataVisibility": ["Private"]},
    {"Operation": "Increment"}, {"Field": "Codes"},
])
def test_uncertain_entries_keep_entire_declaration_under_review(change):
    data, declaration = declarations(["first", "second", "third"])
    declaration["EmbeddedData"][1].update(change)
    report = import_qsf(data)
    assert not any("entry_count" in a for a in report.assignments)
    assert any(d.feature == "BranchLogic" for d in report.diagnostics)


def test_cli_lists_each_write_in_the_same_order(tmp_path):
    data, _ = declarations(["old", "new"])
    path = tmp_path / "input.qsf"
    path.write_text(json.dumps(data))
    report = tmp_path / "report.json"
    result = CliRunner().invoke(app, [
        "surveys", "import-qsf", str(path), "--output", str(tmp_path / "survey.ep"), "--report", str(report)
    ])
    assert result.exit_code == 0, result.output
    writes = json.loads(result.stdout)["data"]["sequential_writes"]
    assert json.loads(report.read_text())["sequential_writes"] == writes
    assert [r["entry_index"] for r in writes] == [0, 1]
