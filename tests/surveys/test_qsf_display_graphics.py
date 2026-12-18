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


def test_inline_caption_keeps_the_versioned_image_after_the_text(rasters):
    data = graphic_source()
    raw = data["SurveyElements"][0]["Payload"]
    raw["Configuration"] = {"TextPosition": "inline"}
    report = import_qsf(data, graphics=rasters)
    assert report.survey["feedback"].question_text == (
        "Look below.\n\n" + r"![Map \[A\]]({{ scenario.qsf_graphic_IM_abc_2 }})"
    )
    assert report.scenario_list[0]["qsf_graphic_IM_abc_2"] == rasters["IM_abc", "2"]
    raw["Configuration"]["TextPosition"] = "unknown"
    assert not import_qsf(data, graphics=rasters).questions[-1]["edsl_names"]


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


@pytest.fixture
def rasters(tmp_path):
    from PIL import Image

    files = {}
    for key, color in [(("IM_abc", "2"), "red"), (("IM_detail", ""), "blue")]:
        path = tmp_path / (color + ".png")
        Image.new("RGB", (3, 2), color).save(path)
        files[key] = FileStore(str(path))
    return files


DETAIL = '<img src="https://study.qualtrics.com/CP/Graphic.php?IM=IM_detail" alt="Detail" width="30" style="width: 30px; height: 20px;" />'


@pytest.mark.parametrize("trailing", [False, True])
def test_inline_pictures_keep_order_dimensions_and_distinct_files(rasters, trailing):
    from edsl import Survey
    from edsl.coop.coop_humanize_schema import SurveyMessageHumanizeSchema

    data = graphic_source()
    q = data["SurveyElements"][0]["Payload"]
    q["QuestionText"] = '<ul><li>Look ' + DETAIL + '</li></ul><font color="#008000">Then</font>' + DETAIL
    if not trailing:
        del q["Graphics"], q["GraphicVersion"], q["GraphicsDescription"]
    result = import_qsf(data, graphics=rasters)
    message = Survey.from_dict(result.survey.to_dict())["feedback"]
    detail = "![Detail]({{ scenario.qsf_graphic_IM_detail }})"
    assert message.question_text == "Look " + detail + "\nThen" + detail + (
        "\n\n" + r"![Map \[A\]]({{ scenario.qsf_graphic_IM_abc_2 }})" if trailing else ""
    )
    options = SurveyMessageHumanizeSchema(**result.humanize_schema["questions"]["feedback"])
    assert bool(options.show_prompt_image) == trailing
    first = options.prompt_content[0].children[0].children[1]
    assert first == options.prompt_content[-1]
    assert (first.alt, first.width, first.height) == ("Detail", 30, 20)
    row = result.scenario_list[0]
    assert row[first.field].base64_string == rasters["IM_detail", ""].base64_string
    assert ("qsf_graphic_IM_abc_2" in row) == trailing
    assert "color: #008000" in result.humanize_schema["survey"]["custom_css"]


@pytest.mark.parametrize("selector", ["TB", "PTB"])
def test_display_pictures_share_scenario_files_and_keep_their_sizes(rasters, selector):
    from edsl import Survey

    data = instrument()
    raw = data["SurveyElements"][0]["Payload"]
    other = DETAIL.replace("IM_detail", "IM_other")
    files = {**rasters, "IM_other": rasters["IM_abc", "2"]}
    raw.update(QuestionType="DB", Selector=selector, QuestionText=DETAIL + " " + other + DETAIL)
    result = import_qsf(data, graphics=files)
    saved = Survey.from_dict(result.survey.to_dict())
    nodes = result.humanize_schema["questions"]["feedback"]["prompt_content"]
    first, space, second, last = nodes
    assert first == last and space == " " and first["field"] != second["field"]
    assert (first["width"], first["height"], first["alt"]) == (30, 20, "Detail")
    for node, file in [(first, files["IM_detail", ""]), (second, files["IM_other"])]:
        assert result.scenario_list[0][node["field"]].base64_string == file.base64_string
        assert node["field"] in saved["feedback"].question_text
    assert not any(d.feature == "Media" for d in result.diagnostics)

    for suffix in [other.replace("30px", "15px"), other.replace("IM_other", "IM_missing")]:
        raw["QuestionText"] = DETAIL + suffix
        result = import_qsf(data, graphics=files)
        assert not result.message_prompts and result.scenario_list is None
        assert any(d.feature == "Media" for d in result.diagnostics)


def test_invalid_inline_picture_leaves_no_partial_bindings(rasters):
    data = graphic_source()
    q = data["SurveyElements"][0]["Payload"]
    for suffix in [
        DETAIL.replace("IM_detail", "IM_missing"), DETAIL.replace("30px", "10px"),
        DETAIL.replace("width=", 'onload="bad()" width='), '<a href="#">Go</a>',
        '<span style="margin-left: -90px">X</span>', '<li>Orphan</li>',
    ]:
        q["QuestionText"] = DETAIL + suffix
        result = import_qsf(data, graphics=rasters)
        assert not result.questions[-1]["edsl_names"]
        assert not result.message_prompts and result.scenario_list is None


def test_legacy_graphic_flags_and_file_reference_survive_only_in_archive(rasters):
    for flags in [
        {"SubSelector": None},
        {"Configuration": {"IncludeDescription": "OFF"}},
        {"Files": "F_item", "FilesDescription": "Original"},
    ]:
        data = graphic_source()
        source = data["SurveyElements"][0]["Payload"]
        source.update(flags)
        assert not import_qsf(data, graphics=rasters).questions[-1]["edsl_names"]
        saved = archived_caption(**dict(source, QuestionID="QID3", DataExportTag="saved"))
        result = import_qsf(saved, graphics=rasters, include_archived_questions=True)
        bank = result.archived_questions
        assert bank.survey["saved"].question_text.startswith("Look below.\n\n![Map")
        assert bank.questions[0]["graphic_source"].items() >= flags.items()
        assert result.scenario_list is None
        assert not import_qsf(saved, include_archived_questions=True).archived_questions.questions[0]["edsl_names"]


def test_graphic_caption_pipes_a_prior_numeric_draw_without_raw_templates(rasters):
    from test_qsf_random_integer_fields import with_fields

    data = with_fields("${rand://int/1000:9999}")
    data["SurveyElements"][-1]["Payload"]["Flow"][0]["EmbeddedData"][0]["Field"] = "My code"
    data["SurveyElements"][0] = graphic_source()["SurveyElements"][0]
    q = data["SurveyElements"][0]["Payload"]
    q["QuestionText"] = "<strong>ID: ${e://Field/My%20code}</strong>"
    result = import_qsf(data, graphics=rasters)
    name = next(item["question"] for item in result.assignments if item["kind"] == "random_integer")
    assert result.survey["feedback"].question_text.startswith(r"**ID\: {{ " + name + ".answer }}**\n\n![Map")
    assert "feedback" not in result.message_prompts
    for suffix in ["{{ other.answer }}", "${e://Field/missing}", "<img src='x'>"]:
        q["QuestionText"] = "${e://Field/My%20code}" + suffix
        assert not import_qsf(data, graphics=rasters).questions[-1]["edsl_names"]


def test_archive_recovers_only_embedded_picture_without_enabling_live_caption(rasters):
    archive = archived_caption(SubSelector="WOTXB", QuestionText=f"<div>{DETAIL}</div>&nbsp;")
    result = import_qsf(archive, graphics=rasters, include_archived_questions=True)
    bank = result.archived_questions
    assert result.scenario_list is None
    saved, = bank.questions
    assert saved["graphic_source"]["SubSelector"] == "WOTXB"
    assert any(d.feature == "GraphicSource" for d in bank.diagnostics)
    node = bank.message_prompts["caption"][0]["children"][0]
    assert bank.scenario_list[0][node["field"]].base64_string == rasters["IM_detail", ""].base64_string
    assert node["width"] == 30 and node["alt"] == "Detail"
    assert not import_qsf(archive, include_archived_questions=True).archived_questions.questions[0]["edsl_names"]
    live = graphic_source("WOTXB")
    raw = live["SurveyElements"][0]["Payload"]
    del raw["Graphics"], raw["GraphicsDescription"], raw["GraphicVersion"]
    raw["QuestionText"] = DETAIL
    assert not import_qsf(live, graphics=rasters).questions[-1]["edsl_names"]


def test_archived_passage_retains_editor_revisions_without_showing_the_old_copy():
    data = archived_caption(SubSelector="WTXB", QuestionText="<b>Today</b>", QuestionText_Unsafe="Yesterday")
    bank = import_qsf(data, include_archived_questions=True).archived_questions
    assert bank.survey["caption"].question_text == "Today"
    assert bank.questions[0]["graphic_source"]["QuestionText_Unsafe"] == "Yesterday"
    for old in ('<script>alert(1)</script>', DETAIL, "${e://Field/value}"):
        data["SurveyElements"][-1]["Payload"]["QuestionText_Unsafe"] = old
        assert not import_qsf(data, include_archived_questions=True).archived_questions.questions[0]["edsl_names"]


def test_caption_link_is_portable_and_validated_with_its_picture(rasters):
    data = graphic_source()
    raw = data["SurveyElements"][0]["Payload"]
    url = "https://example.org/source"
    raw["QuestionText"] = f'<a href="{url}" target="_blank">Reference</a>'
    result = import_qsf(data, graphics=rasters)
    assert result.survey["feedback"].question_text.startswith("Reference\n" + url + "\n\n![Map")
    assert result.message_prompts["feedback"][0]["href"] == url
    assert result.humanize_schema["questions"]["feedback"]["show_prompt_image"]
    raw["QuestionText"] = '<a href="javascript:alert(1)">no</a>'
    assert not import_qsf(data, graphics=rasters).questions[-1]["edsl_names"]


def test_matching_language_echo_only_applies_to_an_archived_image(rasters):
    data = archived_caption(Graphics="IM_abc", GraphicVersion=2, SubSelector="WOTXB",
                            QuestionText="Map", Language={"fr": {"QuestionText": "Map"}})
    bank = import_qsf(data, graphics=rasters, include_archived_questions=True).archived_questions
    assert bank.questions[0]["graphic_source"]["Language"] == {"fr": {"QuestionText": "Map"}}
    data["SurveyElements"][-1]["Payload"]["Language"]["fr"]["QuestionText"] = "Carte"
    assert not import_qsf(data, graphics=rasters, include_archived_questions=True).archived_questions.questions[0]["edsl_names"]


@pytest.mark.parametrize("suffix", ["pdf", "docx"])
def test_original_document_is_bound_only_to_its_own_bank(tmp_path, suffix):
    from click.testing import CliRunner
    from edsl.__main__ import app
    import zipfile

    path = tmp_path / ("study." + suffix)
    if suffix == "pdf":
        path.write_bytes(b"%PDF-1.7\n%%EOF")
    else:
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("[Content_Types].xml", "<Types/>")
            z.writestr("word/document.xml", "<document/>")
    original = FileStore(str(path), extracted_text="")
    data = archived_caption(SubSelector="WOTXB", Files="F_example", FilesDescription="Study notes", QuestionText="&nbsp;")
    report = import_qsf(data, graphics={"F_example": original}, include_archived_questions=True)
    assert report.scenario_list is None
    bank = report.archived_questions
    doc = bank.questions[0]["library_document"]
    assert doc == {"id": "F_example", "field": "qsf_file_F_example", "suffix": suffix}
    assert bank.survey["caption"].question_text == "Study notes\n\n{{ scenario.qsf_file_F_example }}"
    saved = ScenarioList.from_dict(json.loads(json.dumps(bank.scenario_list.to_dict())))
    assert saved[0][doc["field"]].base64_string == original.base64_string
    source = tmp_path / "source.qsf"
    source.write_text(json.dumps(data))
    cli = CliRunner().invoke(app, ["surveys", "import-qsf", str(source),
        "--include-archived-questions", "--graphic", "F_example", str(path), "--output", str(tmp_path / "bank.ep")])
    assert cli.exit_code == 0, cli.output
    assert json.loads(cli.output)["data"]["archived_library_documents"] == {"QID3": doc}
    for files in ({}, {"F_example": "https://example.org/file"}):
        bad = import_qsf(data, graphics=files, include_archived_questions=True).archived_questions
        assert not bad.questions[0]["edsl_names"] and not bad.scenario_list


def test_live_document_requires_one_file_without_hidden_choices_or_captions(tmp_path):
    path = tmp_path / "notes.pdf"
    path.write_bytes(b"%PDF-1.7\n%%EOF")
    files = {"F_notes": FileStore(str(path), extracted_text="")}
    data = graphic_source("WOTXB")
    q = data["SurveyElements"][0]["Payload"]
    for key in ("Graphics", "GraphicsDescription", "GraphicVersion"):
        del q[key]
    q.update(Files="F_notes", FilesDescription="Study [notes]", QuestionText="&nbsp;")
    report = import_qsf(data, graphics=files)
    assert report.survey["feedback"].question_text == r"Study \[notes\]" + "\n\n{{ scenario.qsf_file_F_notes }}"
    assert report.scenario_list[0]["qsf_file_F_notes"].base64_string == files["F_notes"].base64_string
    for change in [
        dict(Choices={"1": {"Display": "Answer"}}), dict(QuestionText_Unsafe=42),
        dict(FilesDescription="{{ secret }}"), dict(QuestionText="Hidden"), dict(GraphicVersion="1"),
    ]:
        data["SurveyElements"][0]["Payload"] = dict(q, **change)
        report = import_qsf(data, graphics=files)
        assert not report.questions[-1]["edsl_names"] and report.scenario_list is None


def graphic_and_file():
    data = graphic_source()
    q = data["SurveyElements"][0]["Payload"]
    q.update(
        Configuration={"QuestionDescriptionOption": "UseText", "IncludeDescription": "OFF"},
        Files="F_previous", FilesDescription="Earlier document",
        QuestionText='<strong><span style="font-size:16px;">Read this.</span></strong>',
        QuestionText_Unsafe='<img src="https://example.org/draft">Old caption',
    )
    return data


def test_graphic_with_file_uses_active_caption_and_records_both_ids(rasters, tmp_path):
    from click.testing import CliRunner
    from edsl import Survey
    from edsl.__main__ import app

    data = graphic_and_file()
    report = import_qsf(data, graphics={**rasters, "F_previous": rasters["IM_detail", ""]})
    info = report.questions[-1]["graphic_file_reference"]
    assert info == {
        "graphic_id": "IM_abc", "version": "2", "field": "qsf_graphic_IM_abc_2",
        "file_id": "F_previous", "file_description": "Earlier document",
        "subselector": "WTXB", "include_description": "OFF",
        "editor_draft": data["SurveyElements"][0]["Payload"]["QuestionText_Unsafe"],
    }
    assert any(d.feature == "GraphicFileReference" for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    text = survey["feedback"].question_text
    assert r"**Read this\.**" in text and "draft" not in text and "F_previous" not in text
    assert "16px" in report.humanize_schema["survey"]["custom_css"]
    assert "Old caption" not in json.dumps(report.humanize_schema)
    rows = ScenarioList.from_dict(report.scenario_list.to_dict())
    assert list(rows[0]) == [info["field"]]
    assert rows[0][info["field"]].base64_string == rasters["IM_abc", "2"].base64_string
    path = tmp_path / "study.qsf"
    path.write_text(json.dumps(data))
    run = CliRunner().invoke(app, [
        "surveys", "import-qsf", str(path), "--output", str(tmp_path / "result.ep"),
        "--graphic", "IM_abc@2", str(tmp_path / "red.png"),
    ])
    assert run.exit_code == 0, run.output
    assert json.loads(run.output)["data"]["graphic_file_references"] == {"QID2": info}


@pytest.mark.parametrize("flags", [
    {"Configuration": {"IncludeDescription": "ON"}}, {"Configuration": {}},
    {"SubSelector": "WOTXB"}, {"Files": "not-an-id"}, {"Download": True},
    {"DataVisibility": {"Private": True}}, {"QuestionText_Safe": "Different"},
    {"ChoiceOrder": ["1"]}, {"Choices": {"1": {"Display": "a"}}},
])
def test_graphic_and_file_never_bypasses_ambiguous_or_hidden_settings(rasters, flags):
    data = graphic_and_file()
    data["SurveyElements"][0]["Payload"].update(flags)
    report = import_qsf(data, graphics=rasters)
    assert not report.questions[-1]["edsl_names"]
    assert "graphic_file_reference" not in report.questions[-1]
    assert report.scenario_list is None


def test_graphic_and_file_needs_the_exact_image_even_without_caption(rasters):
    data = graphic_and_file()
    data["SurveyElements"][0]["Payload"].update(QuestionText="&nbsp;")
    assert not import_qsf(data, graphics={"F_previous": rasters["IM_abc", "2"]}).questions[-1]["edsl_names"]
    report = import_qsf(data, graphics=rasters)
    assert report.survey["feedback"].question_text.startswith("![Map")
    assert not report.survey["feedback"].question_text.startswith("Old caption")


def test_prose_in_archived_link_stays_in_report_only(rasters):
    href = "http://This is prose, no destination!"
    text = f'<div style="text-align: left;"><a href="{href}" target="_blank">Credit</a></div>'
    data = archived_caption(Graphics="IM_abc", GraphicVersion=2, QuestionText=text)
    bank = import_qsf(data, graphics=rasters, include_archived_questions=True).archived_questions
    assert bank.questions[0]["inactive_caption_link"] == {"href": href, "label": "Credit"}
    assert bank.questions[0]["graphic_source"]["QuestionText"] == text
    assert any(d.feature == "InactiveCaptionLink" for d in bank.diagnostics)
    assert bank.survey["caption"].question_text.startswith("Credit\n\n![")
    assert href not in json.dumps(bank.survey.to_dict())
    assert href not in json.dumps(bank.humanize_schema)
    live = graphic_source()
    live["SurveyElements"][0]["Payload"]["QuestionText"] = text
    assert not import_qsf(live, graphics=rasters).questions[-1]["edsl_names"]
    for replacement in ["javascript:go()", "http://host.example/bad path", "http://{{ user }}"]:
        data["SurveyElements"][-1]["Payload"]["QuestionText"] = text.replace(href, replacement)
        bank = import_qsf(data, graphics=rasters, include_archived_questions=True).archived_questions
        assert not bank.questions[0]["edsl_names"]


@pytest.mark.parametrize("archived", [False, True])
def test_switch_translated_caption_without_changing_image_or_source(rasters, archived):
    from edsl import Survey
    from edsl.coop.coop_humanize_schema import validate_humanize_schema

    data = archived_caption(Graphics="IM_abc", GraphicVersion=2) if archived else graphic_source()
    data["SurveyEntry"]["SurveyLanguage"] = "EN"
    q = data["SurveyElements"][-1 if archived else 0]["Payload"]
    q.update(QuestionText="<h2><strong>Map</strong></h2>", Language={
        "FR": {"QuestionText": "<h2><strong>Carte</strong></h2>"},
        "ZH-T": {"QuestionText": '<div><strong><span style="font-size:22px;">地圖<br>說明</div>'},
    })
    original = json.dumps(data)
    report = import_qsf(data, graphics=rasters, include_archived_questions=True)
    bank = report.archived_questions if archived else report
    name = q["DataExportTag"]
    field = "qsf_graphic_IM_abc_2"
    row, = [r for r in bank.questions if r["qid"] == q["QuestionID"]]
    assert row["graphic_caption_languages"]["selected"] == "EN"
    assert row["graphic_caption_languages"]["field"] == field
    assert "font-size: 1.5em" in bank.message_css[name]
    localized = bank.with_graphic_caption_language("ZH-T")
    assert "font-size: 22px" in localized.message_css[name]
    assert localized.survey[name].question_text.startswith("地圖\n說明\n\n![")
    for lang, word in [("FR", "Carte"), ("EN", "Map")]:
        selected = localized.with_graphic_caption_language(lang)
        restored = Survey.from_dict(selected.survey.to_dict())
        assert restored[name].question_text.startswith(word + "\n\n![")
        assert restored[name].question_text.endswith("({{ scenario." + field + " }})")
        assert selected.scenario_list[0][field].base64_string == rasters[("IM_abc", "2")].base64_string
        validate_humanize_schema(restored, selected.humanize_schema)
        assert selected.humanize_schema["questions"][name]["show_prompt_image"]
    assert bank.survey[name].question_text.startswith("Map\n\n![")
    assert json.dumps(data) == original
    with pytest.raises(ValueError, match="language"):
        bank.with_graphic_caption_language("ES")


@pytest.mark.parametrize("lang, variant", [
    ("en", {"QuestionText": "Different"}),
    ("FR", {"QuestionText": "{{ missing }}"}),
    ("FR", {"QuestionText": "{<span>{ missing }</span>}"}),
    ("FR", {"QuestionText": "&#36;{q://QID2/Text}"}),
    ("FR", {"QuestionText": "<script>bad()</script>"}),
    ("FR", {"QuestionText": "<h2 onclick='bad()'>Carte</h2>"}),
    ("FR", {"QuestionText": "<img src='other.png'>Carte"}),
    ("FR", {"QuestionText": "Carte", "Graphics": "IM_xyz"}),
    ("FR", {"QuestionText": "<div><strong>Carte</p>"}),
    ("FR", {"QuestionText": ""}),
])
def test_invalid_language_copy_keeps_graphic_in_review(rasters, lang, variant):
    data = graphic_source()
    data["SurveyEntry"]["SurveyLanguage"] = "EN"
    data["SurveyElements"][0]["Payload"]["Language"] = {lang: variant}
    report = import_qsf(data, graphics=rasters)
    assert not report.questions[-1]["edsl_names"]
    assert report.scenario_list is None
