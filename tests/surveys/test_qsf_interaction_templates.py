"""Discarded zero-target controls need explicit new materials before reuse."""

from copy import deepcopy
import json

import pytest

from edsl import QuestionImageClick
from edsl.coop.coop_humanize_schema import validate_humanize_schema
from edsl.interop.qsf import import_qsf, restore_group_rank, restore_hot_spot
from tests.surveys.test_qsf_scale_templates import example
from tests.test_cli_qsf import invoke


def source(kind):
    data = example()
    raw = data["SurveyElements"][1]["Payload"]
    raw.clear()
    raw.update(
        QuestionID="QIDold", DataExportTag="old", QuestionType=kind,
        QuestionText="<div>Recall</div>", ChoiceOrder=[], Choices=[],
        Validation={"Settings": {"Type": "None"}},
    )
    if kind == "HotSpot":
        raw.update(
            Selector="LikeDislike", Visibility="HiddenUntilHover", Regions=[],
            Answers={"1": {"Display": "Dislike"}, "2": {"Display": "Neutral"}, "3": {"Display": "Like"}},
        )
    else:
        raw.update(Selector="DragAndDrop", SubSelector="NoColumns", Groups=["First", "Last"], NumberOfGroups=2)
    return data, raw


def restore(template, **kwargs):
    inputs = dict(
        graphic_id="IM_test", image=QuestionImageClick.example().stimulus_file(), width=40, height=20,
        regions={"7": ("Left", [(0, 0), (10, 0), (10, 20)]), "3": ("Right", [(20, 0), (40, 0), (40, 20)])},
    )
    return restore_hot_spot(template, **{**inputs, **kwargs})


@pytest.mark.parametrize("kind", ["PGR", "HotSpot"])
def test_restoring_supplied_targets_preserves_source_and_live_survey(kind, tmp_path):
    data, raw = source(kind)
    original = deepcopy(data)
    report = import_qsf(data, include_archived_questions=True)
    assert report.survey.to_dict() == import_qsf(data).survey.to_dict()
    assert report.archived_questions.questions[0]["edsl_names"] == []
    assert data == original
    path = tmp_path / "source.qsf"
    path.write_text(json.dumps(data))
    result, receipt = invoke(path, tmp_path / "live.ep", "--include-archived-questions")
    assert result.exit_code == 0, result.output
    guide = receipt["data"]["interaction_restoration"]["QIDold"]
    bank = json.loads((tmp_path / "live.ep.qsf-report.json").read_text())["archived_questions"]
    template = bank["interaction_templates"]["QIDold"]
    if kind == "PGR":
        assert guide == "restore_group_rank"
        restored = restore_group_rank(template, {"7": "Car", "2": "Hat"})
        assert restored.group_ranks["old"].encode({"First": ["Hat"], "Last": ["Car"]}) == (
            {"7": "1", "2": "0"}, {"7": "1", "2": "1"},
        )
        for items in ({}, {"2": "A", "5": "A"}, {"6": "{{ reader }}"}):
            with pytest.raises(ValueError):
                restore_group_rank(template, items)
    else:
        assert guide == "restore_hot_spot"
        restored = restore(template)
        assert restored.questions[0]["region_ratings"]["regions"] == {"7": "Left", "3": "Right"}
        assert restored.survey["old"].neutral_option == "Neutral"
        for change in ({"regions": {}}, {"width": 10}, {"image": None}, {"graphic_id": ""}):
            with pytest.raises(ValueError):
                restore(template, **change)
    validate_humanize_schema(restored.survey, restored.humanize_schema)
    assert template == raw
    assert report.survey.question_names == ["intro"]


@pytest.mark.parametrize("kind", ["PGR", "HotSpot"])
@pytest.mark.parametrize("change", [
    {"Choices": {"1": {"Display": "Old"}}}, {"QuestionJS": "x()"},
    {"Randomization": {"Type": "All"}}, {"QuestionText": "${e://Field/branch}"},
    {"QuestionText": "<div onclick='x()'>Go</div>"}, {"ChoiceOrder": ["1"]},
    {"Validation": {"Settings": {"Type": "None", "ForceResponse": "ON"}}},
    {"GraphicID": "IM_source"}, {"Regions": [{"Type": "Polygon"}]},
])
def test_incomplete_or_conditional_definition_requires_review(kind, change):
    data, raw = source(kind)
    raw.update(change)
    assert not import_qsf(data, include_archived_questions=True).archived_questions.interaction_templates


@pytest.mark.parametrize("kind", ["PGR", "HotSpot"])
def test_live_unused_and_repeated_placements_cannot_be_templates(kind):
    data, raw = source(kind)
    elements = data["SurveyElements"]
    block = elements[-2]["Payload"][1]
    block["BlockElements"].append(deepcopy(block["BlockElements"][0]))
    assert not import_qsf(data, include_archived_questions=True).archived_questions.interaction_templates
    block["BlockElements"].pop()
    block["Type"] = "Standard"
    assert not import_qsf(data, include_archived_questions=True).archived_questions.interaction_templates
    elements[-1]["Payload"]["Flow"].append({"Type": "Block", "ID": block["ID"]})
    report = import_qsf(data, include_archived_questions=True)
    assert not report.archived_questions or not report.archived_questions.interaction_templates
    assert not next(r for r in report.questions if r["qid"] == raw["QuestionID"])["edsl_names"]
