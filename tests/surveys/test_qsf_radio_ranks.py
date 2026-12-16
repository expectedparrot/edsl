"""Rank cell values stay attached to source IDs through row draws and routing."""

import json

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument
from tests.test_cli_qsf import invoke


def source(force="OFF"):
    data = instrument([["ranker"], ["followup"], ["done"]])
    ranker, followup = [e["Payload"] for e in data["SurveyElements"][:2]]
    ranker.update(
        QuestionType="RO", Selector="RB", SubSelector="TX",
        QuestionText="Rank the projects.",
        Choices={"8": {"Display": "Library"}, "3": {"Display": "Park"}, "5": {"Display": "Mall"}},
        ChoiceOrder=["3", "8", "5"],
        Randomization={"Type": "All", "Advanced": None, "TotalRandSubset": ""},
        Validation={"Settings": {"ForceResponse": force, "Type": "None"}},
    )
    locator = "q://QIDranker/ChoiceNumericEntryValue/8"
    test = dict(Type="Expression", LogicType="Question", QuestionID="QIDranker",
                Operator="EqualTo", ChoiceLocator=locator, LeftOperand=locator, RightOperand="2")
    followup["DisplayLogic"] = {"Type": "BooleanExpression", "0": {"Type": "If", "0": test}}
    return data, ranker, test


@pytest.mark.parametrize("force", ["ON", "OFF"])
def test_radio_ranking_preserves_rank_gaps_and_source_ids(force):
    data, _, _ = source(force)
    report = import_qsf(data)
    assert not any(d.feature == "DisplayLogic" for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    grid = survey["ranker"]
    assert grid.unique_columns and grid.randomize_items
    assert grid.question_items == ["row_3", "row_8", "row_5"]
    assert grid.item_labels["row_8"] == "Library"
    assert grid.question_options == ["1", "2", "3"]
    assert report.humanize_schema["questions"].get("ranker", {}).get("optional", False) == (force == "OFF")
    assert grid.allow_partial == (force == "OFF")
    for value, next_name in [("2", "followup"), ("1", "done"), (None, "done")]:
        answer = {"row_8": value} if value else {}
        assert survey.next_question("ranker", {"ranker": answer}).question_name == next_name


def test_rank_grid_cli_lists_source_keys(tmp_path):
    path = tmp_path / "input.qsf"
    path.write_text(json.dumps(source()[0]))
    result, receipt = invoke(path, tmp_path / "grid.ep")
    assert result.exit_code == 0, result.output
    grid, = receipt["data"]["rank_grids"]
    assert grid["source_id"] == "QIDranker" and grid["target"] == "ranker"
    assert grid["rows"]["8"] == "row_8" and grid["allow_partial"]


@pytest.mark.parametrize("case", ["row", "rank", "operator", "locator", "hidden"])
def test_unknown_rank_test_remains_unresolved(case):
    data, _, test = source()
    if case == "row":
        test["ChoiceLocator"] = test["LeftOperand"] = test["LeftOperand"].replace("/8", "/4")
    elif case == "rank":
        test["RightOperand"] = "4"
    elif case == "operator":
        test["Operator"] = "LessThan"
    elif case == "locator":
        test["QuestionIDFromLocator"] = "QIDother"
    else:
        test["_HiddenExpression"] = True
    assert any(d.feature == "DisplayLogic" for d in import_qsf(data).diagnostics)


@pytest.mark.parametrize("case", ["dynamic", "subset", "input", "missing", "duplicate"])
def test_custom_rank_settings_remain_under_review(case):
    data, raw, _ = source()
    if case == "dynamic":
        raw["DynamicChoices"] = {"Type": "Dynamic"}
    elif case == "subset":
        raw["Randomization"]["Type"] = "SubSet"
    elif case == "input":
        raw["Choices"]["8"]["TextEntry"] = "true"
    elif case == "missing":
        del raw["Choices"]["8"]
    else:
        raw["ChoiceOrder"][0] = "8"
    report = import_qsf(data)
    assert not any(a["kind"] == "rank_grid" for a in report.assignments)
