import json

import pytest

from edsl import FileStore, ScenarioList
from edsl.interop.qsf import import_qsf
from test_qsf_import import instrument


def graphic_source(subselector="WTXB"):
    data = instrument()
    q = data["SurveyElements"][0]["Payload"]
    q.update(QuestionType="DB", Selector="GRB", SubSelector=subselector, QuestionText="Look below.",
             Graphics="IM_abc", GraphicsDescription="Map [A]", GraphicVersion=2)
    return data


@pytest.mark.parametrize("suffix", ["png", "bmp"])
def test_versioned_display_graphic_round_trip(tmp_path, suffix):
    from PIL import Image

    path = tmp_path / f"map.{suffix}"
    Image.new("RGB", (3, 2), "red").save(path)
    image = FileStore(str(path))
    files = {("IM_abc", "2"): image}
    data = graphic_source()
    # The descriptive element is also referenced outside the live flow.
    archived = dict(data["SurveyElements"][0]["Payload"], QuestionID="QID3", DataExportTag="archive_map",
                    SubSelector="WOTXB")
    data["SurveyElements"].append(dict(Element="SQ", PrimaryAttribute="QID3", Payload=archived))
    report = import_qsf(data, graphics=files, include_archived_questions=True)
    for package, name, prefix in ((report, "feedback", "Look below.\n\n"),
                                  (report.archived_questions, "archive_map", "")):
        text = package.survey[name].question_text
        assert text == prefix + r"![Map \[A\]]({{ scenario.qsf_graphic_IM_abc_2 }})"
        assert package.scenario_list_method == "single_scenario"
        rows = ScenarioList.from_dict(json.loads(json.dumps(package.scenario_list.to_dict())))
        assert rows[0]["qsf_graphic_IM_abc_2"].base64_string == image.base64_string
        assert rows[0]["qsf_graphic_IM_abc_2"].mime_type == f"image/{suffix}"
        assert rows[0]["qsf_graphic_IM_abc_2"].suffix == suffix


def test_missing_or_wrong_version_keeps_question_in_review():
    data = graphic_source()
    report = import_qsf(data, graphics={("IM_abc", "1"): None})
    assert report.questions[-1]["edsl_names"] == []
    assert report.scenario_list is None


def test_unconfigured_graphic_only_slot_keeps_its_position():
    data = graphic_source("WOTXB")
    q = data["SurveyElements"][0]["Payload"]
    del q["Graphics"], q["GraphicsDescription"], q["GraphicVersion"]
    q["QuestionText"] = "Click to write the question text"
    report = import_qsf(data)
    assert report.survey.question_names == ["consent", "feedback"]
    assert report.survey["feedback"].question_text == "\u00a0"
    assert report.scenario_list is None
    q["QuestionText"] = '<img src="https://example.org/map.png">'
    assert import_qsf(data).questions[-1]["edsl_names"] == []


def archived_caption(**settings):
    data = instrument()
    raw = dict(
        QuestionType="DB", Selector="GRB", SubSelector="WTXB",
        QuestionID="QID3", DataExportTag="caption", QuestionText="Click to write the question text",
    )
    raw.update(settings)
    data["SurveyElements"].append(dict(Element="SQ", PrimaryAttribute="QID3", Payload=raw))
    return data


def test_archived_graphic_template_without_file_preserves_its_text(tmp_path):
    from edsl import Survey

    for text in ("Click to write the question text", "Look at the next page."):
        data = archived_caption(QuestionText=text)
        report = import_qsf(data, include_archived_questions=True)
        assert report.survey.to_dict() == import_qsf(instrument()).survey.to_dict()
        bank = report.archived_questions
        assert bank.questions[0]["edsl_names"] == ["caption"]
        assert bank.scenario_list is None
        assert Survey.from_dict(bank.survey.to_dict())["caption"].question_text == text

    data = archived_caption(QuestionText='Look <span style="font-size: 16px">here</span>.')
    bank = import_qsf(data, include_archived_questions=True).archived_questions
    path = tmp_path / "archive.ep"
    bank.survey.git.save(path)
    assert Survey.git.load(path, sync_coop=False)["caption"].question_text == "Look here."
    assert bank.humanize_schema["questions"]["caption"]["prompt_content"][1]["children"] == ["here"]
    assert "font-size: 16px" in bank.humanize_schema["survey"]["custom_css"]


def test_archived_caption_never_replaces_a_missing_asset_or_dynamic_content():
    for change in [
        dict(Graphics="IM_missing"), dict(GraphicVersion=2),
        dict(GraphicsDescription="Map"), dict(Files="F_missing"), dict(FilesDescription="Example"),
        dict(QuestionText='<img src="map.png">'), dict(QuestionText="${e://Field/city}"),
        dict(QuestionText_Unsafe='<img src="map.png">'), dict(QuestionText=""),
    ]:
        report = import_qsf(archived_caption(**change), include_archived_questions=True)
        assert report.archived_questions.questions[0]["edsl_names"] == []
    data = graphic_source()
    raw = data["SurveyElements"][0]["Payload"]
    del raw["Graphics"], raw["GraphicsDescription"], raw["GraphicVersion"]
    report = import_qsf(data, include_archived_questions=True)
    assert report.questions[-1]["edsl_names"] == []


def test_formatted_caption_keeps_scenario_image_and_humanize_content(tmp_path):
    from PIL import Image
    from edsl import Survey
    from edsl.coop.coop_humanize_schema import SurveyMessageHumanizeSchema

    path = tmp_path / "map.png"
    Image.new("RGB", (3, 2), "red").save(path)
    files = {("IM_abc", "2"): FileStore(str(path))}
    data = graphic_source()
    q = data["SurveyElements"][0]["Payload"]
    q.update(QuestionText='Look <span style="font-size: 16px">here</span>.',
             Configuration={"NumColumns": 3}, Choices={}, ChoiceOrder=[])
    archived = dict(q, QuestionID="QID3", DataExportTag="copy_map")
    data["SurveyElements"].append(dict(Element="SQ", PrimaryAttribute="QID3", Payload=archived))
    report = import_qsf(data, graphics=files, include_archived_questions=True)
    for package, name in [(report, "feedback"), (report.archived_questions, "copy_map")]:
        text = Survey.from_dict(package.survey.to_dict())[name].question_text
        assert text == "Look here.\n\n" + r"![Map \[A\]]({{ scenario.qsf_graphic_IM_abc_2 }})"
        schema = package.humanize_schema
        assert "font-size: 16px" in schema["survey"]["custom_css"]
        presentation = SurveyMessageHumanizeSchema(**schema["questions"][name])
        assert presentation.show_prompt_image is True
        assert presentation.prompt_content[1].children == ["here"]
        assert package.scenario_list[0]["qsf_graphic_IM_abc_2"].base64_string == files["IM_abc", "2"].base64_string

    assert not import_qsf(data).questions[-1]["edsl_names"]
    for change in [
        dict(QuestionText='<span onclick="go()">Go</span>'),
        dict(QuestionText='<span>${e://Field/city}</span>'),
        dict(QuestionText='<img src="other.png">Second'),
        dict(Choices={"1": {"Display": "Another"}}),
        dict(Configuration={"NumColumns": 0}),
        dict(Configuration={"IncludeDescription": "OFF"}),
    ]:
        data["SurveyElements"][0]["Payload"] = dict(q, **change)
        result = import_qsf(data, graphics=files)
        assert result.questions[-1]["edsl_names"] == []
        assert result.scenario_list is None
