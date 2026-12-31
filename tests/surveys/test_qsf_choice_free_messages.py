"""Optional multiple-choice containers can hold a passage with no response slots."""

import json

from click.testing import CliRunner
import pytest

from edsl import Survey
from edsl.__main__ import app
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_import import choice_free_passage
from tests.surveys.test_qsf_passage_pipes import passage
from tests.surveys.test_qsf_side_by_side import picture_table


def spacer():
    data, raw = choice_free_passage()
    raw.update(QuestionText="&nbsp;", Configuration={"TextPosition": "inline"}, Randomization="All")
    return data, raw


def test_spacer_with_legacy_shuffle_retains_position():
    data, raw = spacer()
    report = import_qsf(data)
    row = report.questions[0]
    assert row["spacer"] and row["edsl_names"] == ["consent"]
    assert not any(d.feature == "Randomization" for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    assert survey.question_names == ["consent", "feedback"]
    assert survey["consent"].question_text == "\u00a0"
    assert raw["Randomization"] == "All"


@pytest.mark.parametrize("change", [
    {"QuestionText": ""}, {"QuestionText_Unsafe": "other"}, {"ChoiceOrder": [1]},
    {"Randomization": "Advanced"}, {"DynamicChoices": {"Locator": "q://QID8"}},
    {"Validation": {"Settings": {"ForceResponse": "ON"}}},
])
def test_ambiguous_blanks_stay_under_review(change):
    data, raw = spacer()
    raw.update(change)
    assert not import_qsf(data).questions[0]["edsl_names"]


@pytest.mark.parametrize("side", ["left", "right"])
def test_picture_float_is_local_to_one_picture(tmp_path, side):
    data, raw = choice_free_passage()
    _, _, files = picture_table(tmp_path)
    raw["QuestionText"] = (
        '<img src="https://example.qualtrics.com/CP/Graphic.php?IM=IM_left" '
        f'style="width: 40px; float: {side};"><span>Caption</span>'
        '<img src="https://example.qualtrics.com/CP/Graphic.php?IM=IM_right">'
    )
    report = import_qsf(data, graphics=files)
    first, caption, second = report.message_prompts["consent"]
    assert first["width"] == 40 and first["field"] != second["field"]
    assert "style_id" not in second and "style_id" not in caption
    assert f'.edsl-prompt-style-{first["style_id"]} {{ float: {side}; }}' in report.message_css["consent"]
    for bad in ("inline", "left; float: right", "left; position: fixed"):
        raw["QuestionText"] = raw["QuestionText"].replace(f"float: {side}", f"float: {bad}")
        assert not import_qsf(data, graphics=files).questions[0]["edsl_names"]
        raw["QuestionText"] = raw["QuestionText"].replace(f"float: {bad}", f"float: {side}")


def test_pasted_typography_preserves_each_scenario_value():
    data = passage()
    raw = data["SurveyElements"][0]["Payload"]
    raw["QuestionText"] = (
        '<span style="font-size: 16px">Think of <span style="color: rgb(0, 0, 0); '
        'display: inline !important; float: none;">the following</span> ${e://Field/subject}</span>'
    )
    report = import_qsf(data)
    assert report.questions[0]["passage_fields"] == ["subject"]
    item = Survey.from_dict(report.survey.to_dict())["read"]
    assert "read" not in report.message_prompts
    assert "font-size: 16px;" in report.message_css["read"]
    assert "color: #000000;" in report.message_css["read"]
    for scenario in report.scenario_list:
        assert item.render({"scenario": scenario}).question_text == (
            "Think of **the following** " + scenario["subject"]
        )


@pytest.mark.parametrize("css", ["position:absolute", "display:none", "color:url(unknown)", "float: left"])
def test_do_not_copy_unrecognized_pasted_styles(css):
    data = passage()
    data["SurveyElements"][0]["Payload"]["QuestionText"] = (
        f'<span style="{css}">' + "${e://Field/subject}</span>"
    )
    assert not import_qsf(data).questions[0]["edsl_names"]


URL = "https://www.youtube.com/embed/aBC12_X-123?rel=0"
PLAYER = f'<iframe width="420" height="315" src="{URL}" frameborder="0" allowfullscreen></iframe>'


def test_archive_keeps_inert_video_reference_and_review(tmp_path):
    data = passage(archived=True)
    data["SurveyElements"][0]["Payload"]["QuestionText"] = PLAYER
    report = import_qsf(data, include_archived_questions=True)
    bank = report.archived_questions
    assert "read" not in report.survey.question_names
    assert bank.questions[0]["archived_video_url"] == URL
    assert any(d.feature == "Media" for d in bank.diagnostics)
    assert bank.survey["read"].question_text == URL
    assert bank.message_prompts["read"] == [{"tag": "a", "href": URL, "children": [URL]}]
    path = tmp_path / "video.qsf"
    path.write_text(json.dumps(data))
    result = CliRunner().invoke(app, [
        "surveys", "import-qsf", str(path), "--include-archived-questions",
        "--output", str(tmp_path / "study.ep"),
    ])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["data"]["archived_video_urls"] == {"read": URL}


@pytest.mark.parametrize("text", [
    PLAYER.replace("youtube.com", "youtube.com.example.org"), PLAYER.replace("rel=0", "autoplay=1"),
    PLAYER.replace("allowfullscreen", 'srcdoc="ignored"'), PLAYER + "more", PLAYER + PLAYER,
])
def test_unsupported_player_requires_review(text):
    data = passage(archived=True)
    data["SurveyElements"][0]["Payload"]["QuestionText"] = text
    report = import_qsf(data, include_archived_questions=True)
    assert not report.archived_questions.questions[0]["edsl_names"]


def test_archived_url_conversion_cannot_replace_live_player():
    data, raw = choice_free_passage()
    raw["QuestionText"] = PLAYER
    assert not import_qsf(data, include_archived_questions=True).questions[0]["edsl_names"]
