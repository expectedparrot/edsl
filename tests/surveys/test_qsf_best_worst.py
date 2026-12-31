"""Best and worst are two different choices, independent of row position."""
import json

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument
from tests.test_cli_qsf import invoke


def source():
    data = instrument([["task"]])
    raw = data["SurveyElements"][0]["Payload"]
    raw.update(
        QuestionType="Matrix", Selector="MaxDiff",
        QuestionText="Choose <b>one</b> in each column.",
        Choices={k: dict(Display=v, ExclusiveAnswer=True)
                 for k, v in zip("538", ("Park", "A <br> school", "House"))},
        ChoiceOrder=[8, 5, 3], ChoiceDataExportTags={"8": "housing"},
        Answers={"2": dict(Display="Least", ExclusiveAnswer=True),
                 "9": dict(Display="Most", ExclusiveAnswer=True)},
        AnswerOrder=[9, 2], Randomization={"Type": "All"},
        Validation={"Settings": {"ForceResponse": "ON", "Type": "None"}},
    )
    return data, raw


def test_max_diff_round_trip_and_cli(tmp_path):
    data, _ = source()
    report = import_qsf(data)
    task = Survey.from_dict(report.survey.to_dict())["task"]
    assert task.question_items == ["row_8", "row_5", "row_3"]
    assert task.item_labels["row_3"] == "A school"
    assert task.question_options == ["Most", "Least"]
    assert task.randomize_items and task.require_all_columns
    assert not report.humanize_schema["questions"]["task"].get("optional")
    path = tmp_path / "input.qsf"
    path.write_text(json.dumps(data))
    result, receipt = invoke(path, tmp_path / "best.ep")
    assert result.exit_code == 0, result.output
    grid, = receipt["data"]["best_worst"]
    assert grid["rows"]["8"] == "row_8" and grid["export_tags"]["8"] == "housing"
    assert grid["columns"] == {"9": "Most", "2": "Least"}


@pytest.mark.parametrize("bad", ["duplicate", "dynamic", "partial", "hidden", "optional",
                                  "missing", "ambiguous", "custom", "columns"])
def test_unrepresentable_max_diff_stays_under_review(bad):
    data, raw = source()
    if bad == "duplicate":
        raw["ChoiceOrder"][0] = 3
    elif bad == "dynamic":
        raw["Choices"]["8"]["Display"] = "${e://Field/unknown}"
    elif bad == "partial":
        raw["Randomization"]["Type"] = "SubSet"
    elif bad == "hidden":
        raw["ChoiceDisplayLogic"] = {"8": {}}
    elif bad == "optional":
        raw["Validation"]["Settings"]["ForceResponse"] = "OFF"
    elif bad == "missing":
        del raw["Answers"]["9"]
    elif bad == "ambiguous":
        raw["Answers"]["9"]["Display"] = "Least"
    elif bad == "custom":
        raw["Answers"]["9"]["ExclusiveAnswer"] = False
    else:
        raw["AnswerRandomization"] = {"Type": "All"}
    report = import_qsf(data)
    assert not report.questions[0]["edsl_names"]
    assert not any(a["kind"] == "best_worst" for a in report.assignments)
