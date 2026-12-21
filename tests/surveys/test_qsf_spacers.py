"""Blank display steps can carry timing, but empty content is not a recovery rule."""

from copy import deepcopy
import json

from click.testing import CliRunner
import pytest

from edsl import Survey
from edsl.__main__ import app
from edsl.coop.coop_humanize_schema import validate_humanize_schema
from edsl.interop.qsf import import_qsf
from edsl.interop.qsf.static_messages import empty_formatting
from tests.surveys.test_qsf_page_timers import source


def wait_page(selector="TB"):
    data, _, timer = source()
    raw = data["SurveyElements"][0]["Payload"]
    raw.update(QuestionType="DB", Selector=selector, QuestionText="&nbsp;")
    timer.update(Selector="I", Configuration={
        "MinSeconds": 6, "MaxSeconds": 6, "ShowTimer": True,
        "CountDirection": "Incrementing", "Seconds": 6,
    })
    return data, raw


def archived(text, **settings):
    data, _ = wait_page()
    data["SurveyElements"].append({
        "Element": "SQ", "PrimaryAttribute": "QID4", "Payload": dict(
            QuestionID="QID4", QuestionType="DB", Selector="TB", QuestionText=text,
            DataExportTag="archived_space", **settings,
        ),
    })
    data["SurveyElements"][2]["Payload"].append({
        "Type": "Trash", "ID": "BL_trash", "Description": "Trash",
        "BlockElements": [{"Type": "Question", "QuestionID": "QID4"}],
    })
    return data


@pytest.mark.parametrize("selector", ["TB", "PTB"])
def test_wait_page_keeps_its_position_duration_and_source_id(tmp_path, selector):
    data, _ = wait_page(selector)
    original = deepcopy(data)
    report = import_qsf(data)
    assert data == original
    row, = [r for r in report.questions if r.get("spacer")]
    assert row["qid"] == "QID2" and row["edsl_names"] == ["feedback"]
    path = str(tmp_path / "wait.ep")
    report.survey.save(path, sync_coop=False)
    saved = Survey.load(path)
    validate_humanize_schema(saved, report.humanize_schema)
    assert saved["feedback"].question_text == "\u00a0"
    assert saved["feedback"].answer_question_directly()["answer"] == "continued"
    timer, = report.page_timers
    assert timer["source_page"] == 2 and timer["qid"] == "QID3"
    binding = timer["timer"]
    assert saved.question_groups[binding["page"]["group"]] == (1, 1)
    assert binding["show_timer"] == {"direction": "up"}
    assert binding["min_seconds"] == binding["auto_advance_seconds"] == 6


@pytest.mark.parametrize("settings", [
    {"QuestionText": ""}, {"QuestionText": " "}, {"QuestionText": "<br>"},
    {"QuestionText_Unsafe": "An earlier passage"},
    {"QuestionText_Safe": "<img src='archive.png'>"},
    {"QuestionJS": "loadContent()"}, {"Graphics": "IM_abc"},
    {"DisplayLogic": {"Type": "Unrecognized"}}, {"Files": "F_abcd"},
])
def test_incomplete_content_cannot_create_a_timed_wait(settings):
    data, raw = wait_page()
    raw.update(settings)
    report = import_qsf(data)
    assert not any(row.get("spacer") for row in report.questions)
    assert report.humanize_schema is None


WRAPPERS = (
    '<div data-grammarly-part="highlights" style="position: absolute; left: 0px;">'
    '<div style="width: 82px; height: 132px;"></div></div>'
    '<div data-grammarly-part="button"><div class="editor" title="Protected by Grammarly">'
    '&nbsp;</div></div>'
)
LAYOUT = '<span style="left: 1.5px; font-size: 16px; transform: scaleX(0.95)"><br></span>'


@pytest.mark.parametrize("text", [WRAPPERS, LAYOUT])
def test_archive_keeps_only_the_spacer_and_preserves_live_survey(text):
    data = archived(text, QuestionText_Safe="<div>&nbsp;</div>")
    original = deepcopy(data)
    live = import_qsf(data)
    report = import_qsf(data, include_archived_questions=True)
    assert data == original and live.survey.to_dict() == report.survey.to_dict()
    assert live.humanize_schema == report.humanize_schema
    bank = report.archived_questions
    row, = bank.questions
    assert row["spacer"] and row["locations"] == [{"scope": "trash", "block_id": "BL_trash"}]
    saved = Survey.from_dict(bank.survey.to_dict())
    assert saved["archived_space"].question_text == "\u00a0"
    assert "archived_space" not in bank.humanize_schema["questions"]
    validate_humanize_schema(saved, bank.humanize_schema)


@pytest.mark.parametrize("addition", [
    '<div style="background: url(box.png)"></div>', '<div class="content"></div>',
    '<span onclick="show()"></span>', "<img>", "<iframe></iframe>", "<hr>",
    "<span>", "<div></span>", "<!--note-->", "${e://Field/late}",
    '<div data-grammarly-part="button">text</div>', "<br title='prompt'/>",
])
def test_unknown_or_content_bearing_markup_is_not_an_archived_spacer(addition):
    assert not empty_formatting(WRAPPERS + addition)
    bank = import_qsf(archived(WRAPPERS + addition), include_archived_questions=True).archived_questions
    row, = bank.questions
    assert not row.get("spacer")
    # A visible label, media reference or pipe still takes the ordinary
    # content path. A source with no visible text must remain unresolved.
    for name in row["edsl_names"]:
        assert bank.survey[name].question_text.strip()


@pytest.mark.parametrize("settings", [
    {"QuestionText_Safe": "Other instructions"}, {"QuestionText_Unsafe": "<object></object>"},
    {"QuestionText_Unsafe": "<hr/>"}, {"QuestionText_Unsafe": "${q://QID9/ChoiceTextEntryValue}"},
    {"Configuration": {"Dynamic": "true"}}, {"Choices": {"1": {"Display": "missing"}}},
])
def test_every_archived_copy_and_setting_must_allow_an_empty_display(settings):
    bank = import_qsf(archived(LAYOUT, **settings), include_archived_questions=True).archived_questions
    assert not bank.questions[0]["edsl_names"]


def test_cli_separates_live_and_deleted_spacers(tmp_path):
    path = tmp_path / "spaces.qsf"
    path.write_text(json.dumps(archived(WRAPPERS)))
    result = CliRunner().invoke(app, [
        "surveys", "import-qsf", str(path), "--include-archived-questions",
        "--output", str(tmp_path / "spaces.ep"),
    ])
    assert result.exit_code == 0, result.output
    summary = json.loads(result.output)["data"]
    live, = summary["spacers"]
    deleted, = summary["archived_spacers"]
    assert live["qid"] == "QID2" and live["flow_id"] == "FL_2"
    assert deleted["qid"] == "QID4" and deleted["locations"][0]["scope"] == "trash"


def test_deleted_editor_copy_retains_the_original_and_supplied_picture():
    from edsl import QuestionImageClick

    image = QuestionImageClick.example().stimulus_file()
    draft = ('<font size="5">Read this first</font>'
             '<img src="https://example.qualtrics.com/CP/Graphic.php?IM=IM_chart" width="129">')
    data = archived(LAYOUT, QuestionText_Unsafe=draft)
    missing = import_qsf(data, include_archived_questions=True).archived_questions
    assert not missing.questions[0]["edsl_names"]
    report = import_qsf(data, graphics={"IM_chart": image}, include_archived_questions=True)
    bank = report.archived_questions
    row, = bank.questions
    assert row["editor_passage"] == {"source": "QuestionText_Unsafe", "original_prompt": LAYOUT}
    name, = row["edsl_names"]
    assert name not in report.survey.question_names
    assert "Read this first" in bank.survey[name].question_text
    assert any(d.feature == "EditorPassage" for d in bank.diagnostics)
    picture = bank.humanize_schema["questions"][name]["prompt_content"][-1]
    assert picture["width"] == 129
    assert bank.scenario_list[0][picture["field"]].base64_string == image.base64_string


@pytest.mark.parametrize("draft", [
    '<script>alert(1)</script>Read', '<a href="javascript:alert(1)">Read</a>',
    '<div onclick="go()">Read</div>', 'Read {{ user }}', 'Read ${e://Field/name}',
])
def test_deleted_editor_copy_rejects_active_or_dynamic_content(draft):
    data = archived(LAYOUT, QuestionText_Unsafe=draft)
    bank = import_qsf(data, include_archived_questions=True).archived_questions
    assert not bank.questions[0]["edsl_names"]


def test_cli_identifies_alternate_editor_text_only_in_trash(tmp_path):
    data = archived(LAYOUT, QuestionText_Unsafe="<b>Old instructions</b>")
    path = tmp_path / "draft.qsf"
    path.write_text(json.dumps(data))
    result = CliRunner().invoke(app, [
        "surveys", "import-qsf", str(path), "--include-archived-questions",
        "--output", str(tmp_path / "draft.ep"),
    ])
    assert result.exit_code == 0, result.output
    row, = json.loads(result.output)["data"]["archived_editor_passages"]
    assert row["qid"] == "QID4" and row["editor_passage"]["original_prompt"] == LAYOUT
