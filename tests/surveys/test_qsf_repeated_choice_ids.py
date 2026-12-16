"""A fixed radio order can reference the same answer twice in succession."""

from copy import deepcopy
import json

from click.testing import CliRunner
import pytest

from edsl import Survey
from edsl.__main__ import app
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_choice_slots import authored


def fixture():
    data = authored("SAHR")
    raw = data["SurveyElements"][0]["Payload"]
    del raw["Randomization"]
    raw["ChoiceOrder"] = [3, "2", 2, 1, 4, 5]
    raw["RecodeValues"] = {"1": "4", "2": "2", "3": "1", "4": "5", "5": "6"}
    return data, raw


def test_repeated_id_preserves_original_order_and_nonconsecutive_codes():
    data, raw = fixture()
    original = deepcopy(data)
    result = import_qsf(data)
    assert data == original
    qid = raw["QuestionID"]
    source, = [q for q in result.source.questions if q.id == qid]
    assert [c.id for c in source.choices] == ["3", "2", "2", "1", "4", "5"]
    assert result.repeated_choice_ids == {qid: {
        "source_order": ["3", "2", "2", "1", "4", "5"],
        "choice_ids": ["3", "2", "1", "4", "5"],
        "recode_values": raw["RecodeValues"],
    }}
    saved = Survey.from_dict(result.survey.to_dict())
    assert saved["answer"].question_options == ["Blue", "Green", "Red", "Other", "Hidden"]
    assert any(d.feature == "ChoiceOrder" and d.source_id == qid for d in result.diagnostics)


def test_same_label_different_ids_stay_distinct():
    data, raw = fixture()
    raw["Choices"]["3"]["Display"] = "Green"
    report = import_qsf(data)
    assert report.survey["answer"].question_options[:2] == ["Green [3]", "Green [2]"]


def test_cli_and_saved_report_include_the_order_recovery(tmp_path):
    data, raw = fixture()
    raw["Randomization"] = {"Type": "None", "ConsistentScaleReversal": True}
    raw["ChoiceGroups"] = {"cg_1": {"Options": []}}
    src = tmp_path / "source.qsf"
    src.write_text(json.dumps(data))
    report = tmp_path / "report.json"
    result = CliRunner().invoke(app, [
        "surveys", "import-qsf", str(src), "--output", str(tmp_path / "survey.ep"), "--report", str(report)
    ])
    assert result.exit_code == 0, result.output
    summary = json.loads(result.stdout)["data"]
    assert summary["repeated_choice_ids"] == json.loads(report.read_text())["repeated_choice_ids"]
    assert summary["repeated_choice_ids"][raw["QuestionID"]]["choice_ids"] == list("32145")


@pytest.mark.parametrize("fault", [
    "separated", "missing", "unplaced", "no codes", "same code", "partial codes",
    "write-in", "dynamic", "group", "shuffle", "subset", "checkbox", "duplicate question",
])
def test_ambiguous_order_is_not_collapsed(fault):
    data, raw = fixture()
    if fault == "separated":
        raw["ChoiceOrder"] = [3, 2, 1, 2, 4, 5]
    elif fault == "missing":
        raw["ChoiceOrder"].append("99")
    elif fault == "unplaced":
        raw["ChoiceOrder"].pop()
    elif fault == "no codes":
        del raw["RecodeValues"]
    elif fault == "same code":
        raw["RecodeValues"]["2"] = "1"
    elif fault == "partial codes":
        del raw["RecodeValues"]["2"]
    elif fault == "write-in":
        raw["Choices"]["2"]["TextEntry"] = "true"
    elif fault == "dynamic":
        raw["ChoiceDisplayLogic"] = {"2": {"Type": "BooleanExpression"}}
    elif fault == "group":
        raw["ChoiceGroups"] = {"cg_1": {"Options": ["2"]}}
    elif fault == "shuffle":
        raw["Randomization"] = {"Type": "All"}
    elif fault == "subset":
        raw["Randomization"] = {"Type": "Advanced", "Advanced": {"RandomSubSet": ["2"]}}
    elif fault == "checkbox":
        raw["Selector"] = "MAVR"
    else:
        data["SurveyElements"].append(deepcopy(data["SurveyElements"][0]))
    assert not import_qsf(data).repeated_choice_ids
