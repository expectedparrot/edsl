"""A zero-column display is distinct from a single-choice carousel."""

from copy import deepcopy
import json

import pytest

from edsl import FileStore, Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_matrix_statement_order import matrix_source
from tests.surveys.test_qsf_page_timers import source as timed_source
from tests.test_cli_qsf import invoke


def example_list():
    data, raw = matrix_source()
    raw.update(QuestionText="<strong>Examples:</strong>", Answers=[], AnswerOrder=[])
    for choice in raw["Choices"].values():
        choice["Display"] = "• " + choice["Display"]
    return data, raw


def test_question_order_keeps_heading_fixed_and_list_on_one_page(tmp_path):
    data, raw = example_list()
    original = deepcopy(data)
    report = import_qsf(data)
    assert data == original
    saved = Survey.from_dict(report.survey.to_dict())
    heading, *items = saved.questions
    assert heading.question_text == "Examples:"
    assert [item.question_text for item in items] == ["• Juice", "• Tea", "• Water"]
    assert all(q.question_type == "survey_message" for q in saved.questions)
    assert (0, 3) in saved.question_groups.values()
    assert report.humanize_schema["survey"]["presentation"] == "group"
    orders = {tuple(saved.draw_question_plan(order_seed=i)["order"]) for i in range(30)}
    assert len(orders) > 1
    assert all(o[0] == "preference" and set(o[1:]) == {q.question_name for q in items} for o in orders)
    path = tmp_path / "list.qsf"
    path.write_text(json.dumps(data))
    output, receipt = invoke(path, tmp_path / "list.ep")
    assert output.exit_code == 0, output.output
    result, = receipt["data"]["matrix_displays"]
    assert result["shuffle"] and result["rows"] == {
        str(k): item.question_name for k, item in zip(raw["ChoiceOrder"], items, strict=True)
    }


@pytest.mark.parametrize("change", ["missing", "dynamic", "force", "write_in", "no_bullet", "locator", "subset"])
def test_no_inference_from_missing_columns_alone(change):
    data, raw = example_list()
    if change == "missing":
        raw.pop("Answers")
    elif change == "dynamic":
        raw["DynamicAnswers"] = {"Locator": "q://QID0/ChoiceGroup/SelectedChoices"}
    elif change == "force":
        raw["Validation"]["Settings"]["ForceResponse"] = "ON"
    elif change == "write_in":
        raw["Choices"]["2"]["TextEntry"] = True
    elif change == "no_bullet":
        raw["Choices"]["2"]["Display"] = "Juice"
    elif change == "locator":
        data["SurveyElements"][0]["Payload"]["QuestionText"] = "${q://QID1/ChoiceGroup/SelectedChoices}"
    else:
        raw["Randomization"] = {"Type": "Advanced"}
    assert not any("matrix_display" in r for r in import_qsf(data).questions)


def timed_grid(tmp_path, *, paired=False):
    from PIL import Image

    path = tmp_path / "card.png"
    Image.new("RGB", (4, 3), "red").save(path)
    data, block, _ = timed_source()
    raw = data["SurveyElements"][0]["Payload"]
    raw.update(QuestionType="Matrix", Selector="Likert", SubSelector="SingleAnswer",
               Choices=[], ChoiceOrder=[], Answers=[], AnswerOrder=[],
               QuestionText='<div>Read this<img src="https://school.qualtrics.com/CP/Graphic.php?IM=IM_abc"></div>',
               Validation={"Settings": {"ForceResponse": "OFF", "Type": "None"}})
    if paired:
        policy = {"Type": "Advanced", "Advanced": {
            "FixedOrder": ["{~Randomized~}"] * 3, "RandomizeAll": ["2", "19", "8"],
        }}
        raw["Randomization"] = policy
        raw["Validation"]["Settings"]["ForceResponse"] = "ON"
        _, grid = matrix_source()
        grid.update(QuestionID="QID4", Randomization=deepcopy(policy))
        data["SurveyElements"].append(dict(Element="SQ", PrimaryAttribute="QID4", Payload=grid))
        block["BlockElements"].extend([{"Type": "Page Break"}, {"Type": "Question", "QuestionID": "QID4"}])
    return data, raw, {("IM_abc", ""): FileStore(str(path))}


@pytest.mark.parametrize("paired", [True, False])
def test_timed_image_and_following_scale(tmp_path, paired):
    data, raw, graphics = timed_grid(tmp_path, paired=paired)
    original = deepcopy(data)
    report = import_qsf(data, graphics=graphics)
    assert data == original
    info, = [r["matrix_display"] for r in report.questions if r.get("matrix_display")]
    assert info["following_grid"] == ("QID4" if paired else None)
    assert info["timer_id"] == "QID3"
    assert report.survey["feedback"].question_type == "survey_message"
    assert "scenario.qsf_graphic_IM_abc" in report.survey["feedback"].question_text
    assert report.scenario_list[0]["qsf_graphic_IM_abc"].base64_string == graphics["IM_abc", ""].base64_string
    timer = report.page_timers[0]["timer"]
    assert report.survey.question_groups[timer["page"]["group"]] == (1, 1)
    if paired:
        assert report.survey["preference"].randomize_items


@pytest.mark.parametrize("change", ["file", "columns", "different", "no_timer", "no_witness", "partial"])
def test_unresolved_controls_do_not_become_timed_messages(tmp_path, change):
    data, raw, graphics = timed_grid(tmp_path, paired=True)
    if change == "file":
        graphics.clear()
    elif change == "columns":
        raw["AnswerOrder"] = [7]
    elif change == "different":
        data["SurveyElements"][-1]["Payload"].pop("Randomization")
    elif change == "no_timer":
        del data["SurveyElements"][2]["Payload"][0]["BlockElements"][3]
    elif change == "no_witness":
        data["SurveyElements"][2]["Payload"][0]["BlockElements"].pop()
    else:
        raw["Randomization"]["Advanced"]["RandomSubSet"] = ["2"]
    assert not any("matrix_display" in r for r in import_qsf(data, graphics=graphics).questions)


@pytest.mark.parametrize("advance,progress", [(False, True), (True, False)])
def test_carousel_reuses_matrix_and_answer_order(tmp_path, advance, progress):
    data, raw = matrix_source()
    raw.update(SubSelector="SACV", Configuration={"AutoadvanceStatements": advance, "ShowProgress": progress},
               AnswerOrder=["2", "1"], RecodeValues={"2": "99"})
    report = import_qsf(data)
    item, = Survey.from_dict(report.survey.to_dict()).questions
    assert item.question_type == "matrix" and item.randomize_items and item.allow_partial
    assert item.question_options == ["High", "Low"]
    assert next(q for q in report.source.questions if q.id == "QID1").scale[0].recode == "99"
    settings = report.humanize_schema["questions"]["preference"]
    assert settings["format"] == {"type": "carousel", "advance_on_select": advance}
    assert (".edsl-matrix-carousel-status" in report.message_css.get("preference", "")) != progress
    path = tmp_path / "carousel.qsf"
    path.write_text(json.dumps(data))
    output, receipt = invoke(path, tmp_path / "carousel.ep")
    assert output.exit_code == 0, output.output
    assert receipt["data"]["matrix_carousels"][0]["advance_on_select"] == advance
    raw["Configuration"]["ShowProgress"] = "unknown"
    assert not import_qsf(data).survey.questions
