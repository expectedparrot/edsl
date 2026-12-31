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


def rank_boxes(selector="VR"):
    data, raw, test = source()
    raw.update(Selector=selector, Randomization={
        "Type": "Advanced", "EvenPresentation": False,
        "Advanced": {
            "FixedOrder": ["{~Randomized~}"] * 3, "RandomizeAll": ["5", "3", "8"],
            "RandomSubSet": [], "Undisplayed": [], "TotalRandSubset": 0,
        },
    })
    return data, raw


@pytest.mark.parametrize("selector", ["VR", "HR"])
def test_independent_rank_boxes_keep_ids_on_their_page(tmp_path, selector):
    data, _ = rank_boxes(selector)
    report = import_qsf(data)
    assert not any(d.feature in ("DisplayLogic", "Randomization") for d in report.diagnostics)
    path = tmp_path / "source.qsf"
    path.write_text(json.dumps(data))
    result, receipt = invoke(path, tmp_path / "rank.ep")
    assert result.exit_code == 0, result.output
    boxes, = receipt["data"]["rank_text_boxes"]
    assert boxes["selector"] == selector and not boxes["archived"]
    assert boxes["rows"] == {"3": "ranker_3", "8": "ranker_8", "5": "ranker_5"}
    survey = Survey.git.load(tmp_path / "rank.ep", sync_coop=False)
    block, = survey.question_order["blocks"]
    assert block["fixed_page_slots"] and block["method"] == "permute"
    assert block["questions"] == ["ranker_3", "ranker_8", "ranker_5"]
    for name in block["questions"]:
        assert survey[name].question_type == "numerical"
        settings = report.humanize_schema["questions"][name]
        assert settings["optional"] and not settings["format"]["show_total"]
        assert settings["format"]["layout"] == ("vertical" if selector == "VR" else "horizontal")
    rule, = survey.rule_collection.non_default_rules
    assert not rule.evaluate({"ranker_8.answer": 2, "ranker_3.answer": 2})
    assert rule.evaluate({"ranker_8.answer": None, "ranker_3.answer": 2})


@pytest.mark.parametrize("case", ["partial", "duplicate", "hidden", "even", "write_in", "constrained"])
def test_rank_boxes_do_not_silently_discard_constraints(case):
    data, raw = rank_boxes()
    order = raw["Randomization"]["Advanced"]
    if case == "partial":
        order["FixedOrder"][0] = "5"
    elif case == "duplicate":
        order["RandomizeAll"][0] = "3"
    elif case == "hidden":
        order["Undisplayed"] = ["3"]
    elif case == "even":
        raw["Randomization"]["EvenPresentation"] = True
    elif case == "write_in":
        raw["Choices"]["3"]["TextEntry"] = True
    else:
        raw["Validation"]["Settings"]["Type"] = "Consecutive"
    report = import_qsf(data)
    assert not report.numeric_row_settings
    assert not any(row.get("rank_text_boxes") for row in report.questions)


def test_select_box_uses_an_optional_ordered_list():
    data, raw, _ = source()
    raw.update(Selector="SB", SubSelector=None, Randomization=None)
    raw["Validation"]["Settings"]["ForceResponse"] = None
    report = import_qsf(data)
    question = report.survey["ranker"]
    assert question.question_type == "rank" and question.num_selections == 3
    assert report.humanize_schema["questions"]["ranker"] == {"initial_ranking": "empty", "optional": True}
    rank = report.rankings["ranker"]
    assert rank.decode(rank.encode(["Mall", "Park", "Library"])) == ["Mall", "Park", "Library"]
