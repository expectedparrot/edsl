"""The QSF CLI preserves review evidence and never silently blesses a draft."""

import importlib
import io
import json
from pathlib import Path

from click.testing import CliRunner
import pytest

from edsl.__main__ import app
from edsl.cli_shared import load_any_object
from tests.surveys.test_qsf_import import instrument


@pytest.fixture
def source(tmp_path):
    data = instrument()
    data["SurveyElements"][1]["Payload"]["RecodeValues"] = {"7": "70", "3": "30"}
    path = tmp_path / "source.qsf"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def invoke(source, output, *args):
    result = CliRunner().invoke(
        app, ["surveys", "import-qsf", str(source), "--output", str(output), *args]
    )
    return result, json.loads(result.stdout)


def test_sampled_choice_import_links_to_the_same_recipe_as_the_saved_survey(source, tmp_path):
    data = json.loads(source.read_text())
    data["SurveyElements"][1]["Payload"]["Randomization"] = {"Type": "SubSet", "TotalRandSubset": "1"}
    source.write_text(json.dumps(data))
    path = tmp_path / "sample.ep"
    result, imported = invoke(source, path, "--strict")
    assert result.exit_code == 0, result.output
    result = CliRunner().invoke(app, ["surveys", "show", str(path)])
    assert result.exit_code == 0, result.output
    saved = json.loads(result.output)["data"]
    assert saved["questions"][0]["option_sample_size"] == 1
    assert saved["randomization_guides"] == imported["data"]["randomization_guides"] == [
        "ep skills show edsl-surveys --reference references/sampled-options.md"
    ]


@pytest.mark.parametrize("suffix", [".ep", ".json", ".json.gz"])
def test_clean_import_round_trip_and_source_mappings(source, tmp_path, suffix):
    destination = tmp_path / ("draft" + suffix)
    original = source.read_bytes()
    result, envelope = invoke(source, destination, "--strict")
    assert result.exit_code == 0, result.output
    data = envelope["data"]
    assert data["question_count"] == 2
    assert "randomization_guides" not in data
    assert data["requires_review"] is False
    assert data["diagnostic_count"] == 0
    assert envelope["warnings"] == []
    survey = load_any_object(str(destination), expected_object_type="Survey")
    assert survey.question_names == ["consent", "feedback"]
    assert survey.questions[0].question_options == ["Oui", "Non"]
    report = json.loads(
        (tmp_path / (destination.name + ".qsf-report.json")).read_text()
    )
    assert report["format"] == "edsl-qsf-import-report-v1"
    assert report["questions"][0]["qid"] == "QID1"
    assert report["questions"][0]["edsl_names"] == ["consent"]
    source_question = next(
        q for q in report["source"]["questions"] if q["id"] == "QID1"
    )
    assert [(c["id"], c["recode"]) for c in source_question["choices"]] == [
        ("7", "70"),
        ("3", "30"),
    ]
    assert report["survey"] == json.loads(json.dumps(survey.to_dict()))
    assert source.read_bytes() == original


@pytest.mark.parametrize("strict", [False, True])
def test_diagnostics_are_saved_even_when_strict_rejects(source, tmp_path, strict):
    qsf = json.loads(source.read_text())
    qsf["SurveyElements"][-1]["Payload"]["Flow"].append(
        {"Type": "WebService", "FlowID": "FL_8"}
    )
    source.write_text(json.dumps(qsf))
    destination = tmp_path / "draft.ep"
    report_path = tmp_path / "evidence" / "report.json"
    result, envelope = invoke(
        source,
        destination,
        "--report",
        str(report_path),
        *(["--strict"] if strict else [])
    )
    report = json.loads(report_path.read_text())
    assert report["requires_review"] is True
    assert any(
        d["source_id"] == "FL_8" and d["feature"] == "WebService"
        for d in report["diagnostics"]
    )
    if strict:
        assert result.exit_code == 5
        assert envelope["error"]["code"] == "QSF_REVIEW_REQUIRED"
        assert envelope["error"]["details"][0]["report"]["path"] == str(report_path)
        assert not destination.exists()
    else:
        assert result.exit_code == 0, result.output
        assert envelope["data"]["requires_review"] is True
        assert envelope["warnings"][0]["code"] == "QSF_REVIEW_REQUIRED"
        assert destination.exists()


def test_url_and_non_utf8_export(tmp_path, monkeypatch):
    importer = importlib.import_module("edsl.interop.qsf.importer")
    content = json.dumps(instrument(), ensure_ascii=False).encode("cp1252")

    def download(request, timeout):
        assert request.full_url == "https://example.test/export.qsf"
        assert timeout == 30
        return io.BytesIO(content)

    monkeypatch.setattr(importer, "urlopen", download)
    result, envelope = invoke(
        "https://example.test/export.qsf", tmp_path / "draft.ep", "--encoding", "cp1252"
    )
    assert result.exit_code == 0, result.output
    assert envelope["status"] == "ok"


@pytest.mark.parametrize(
    "content,code",
    [
        ("not json", "INVALID_JSON"),
        ("{}", "QSF_IMPORT_ERROR"),
        ("[]", "QSF_IMPORT_ERROR"),
    ],
)
def test_invalid_inputs_return_json_without_outputs(source, tmp_path, content, code):
    source.write_text(content)
    destination = tmp_path / "draft.ep"
    result, envelope = invoke(source, destination)
    assert result.exit_code != 0
    assert envelope["error"]["code"] == code
    assert not destination.exists()
    assert not (tmp_path / "draft.ep.qsf-report.json").exists()


def test_missing_file_and_unknown_encoding(tmp_path):
    result, envelope = invoke(tmp_path / "missing.qsf", tmp_path / "draft.ep")
    assert result.exit_code == 3
    assert envelope["error"]["code"] == "FILE_NOT_FOUND"
    result, envelope = invoke(
        tmp_path / "missing.qsf", tmp_path / "draft.ep", "--encoding", "not-an-encoding"
    )
    assert result.exit_code == 2
    assert envelope["error"]["code"] == "USAGE_ERROR"


@pytest.mark.parametrize(
    "conflict", ["source", "report", "existing-output", "existing-report"]
)
def test_output_paths_are_protected(source, tmp_path, conflict):
    destination = tmp_path / "draft.json"
    report = tmp_path / "report.json"
    if conflict == "source":
        report = source
    elif conflict == "report":
        report = destination
    elif conflict == "existing-output":
        destination.write_text("keep draft")
    else:
        report.write_text("keep report")
    before = {p: p.read_bytes() for p in (source, destination, report) if p.exists()}
    result, envelope = invoke(source, destination, "--report", str(report))
    assert result.exit_code == 2
    assert envelope["error"]["code"] == "USAGE_ERROR"
    assert all(p.read_bytes() == content for p, content in before.items())


def test_no_supported_questions_keeps_report_only(source, tmp_path):
    qsf = json.loads(source.read_text())
    for element in qsf["SurveyElements"]:
        if element["Element"] == "SQ":
            element["Payload"]["QuestionType"] = "Unsupported"
    source.write_text(json.dumps(qsf))
    destination = tmp_path / "draft.ep"
    result, envelope = invoke(source, destination)
    assert result.exit_code == 5
    assert envelope["error"]["code"] == "QSF_NO_QUESTIONS"
    assert not destination.exists()
    assert (tmp_path / "draft.ep.qsf-report.json").exists()


@pytest.mark.parametrize("feature", ["Randomizer", "RandomizeQuestions"])
def test_untranslated_randomization_cannot_pass_strict_import(
    source, tmp_path, feature
):
    qsf = json.loads(source.read_text())
    if feature == "Randomizer":
        flow = qsf["SurveyElements"][-1]["Payload"]
        flow["Flow"] = [
            {
                "Type": "BlockRandomizer",
                "FlowID": "FL_random",
                "SubSet": 2,
                "EvenPresentation": True,
                "Flow": flow["Flow"],
            }
        ]
        source_id = "FL_random"
    else:
        block = qsf["SurveyElements"][2]["Payload"][0]
        block["Options"] = {"RandomizeQuestions": "RandomizeAll"}
        source_id = block["ID"]
    source.write_text(json.dumps(qsf))
    destination = tmp_path / "draft.ep"
    result, envelope = invoke(source, destination, "--strict")
    assert result.exit_code == 5
    assert envelope["error"]["code"] == "QSF_REVIEW_REQUIRED"
    report = json.loads((tmp_path / "draft.ep.qsf-report.json").read_text())
    assert any(
        d["source_id"] == source_id and d["feature"] == feature
        for d in report["diagnostics"]
    )
    assert not destination.exists()


def test_download_failure_returns_remote_error(tmp_path, monkeypatch):
    from urllib.error import URLError

    importer = importlib.import_module("edsl.interop.qsf.importer")

    def fail(*args, **kwargs):
        raise URLError("test download failure")

    monkeypatch.setattr(importer, "urlopen", fail)
    result, envelope = invoke("https://example.test/missing.qsf", tmp_path / "draft.ep")
    assert result.exit_code == 6
    assert envelope["error"]["code"] == "REMOTE_ERROR"


def test_survey_write_failure_retains_report(source, tmp_path, monkeypatch):
    from edsl.cli_commands import survey_qsf

    def fail(*args, **kwargs):
        raise OSError("test write failure")

    monkeypatch.setattr(survey_qsf, "save_new_edsl_object", fail)
    result, envelope = invoke(source, tmp_path / "draft.ep")
    assert result.exit_code == 1
    assert envelope["error"]["code"] == "QSF_WRITE_ERROR"
    assert (tmp_path / "draft.ep.qsf-report.json").exists()


def test_report_publish_does_not_overwrite_competing_file(
    source, tmp_path, monkeypatch
):
    from edsl.cli_commands import survey_qsf

    report = tmp_path / "report.json"
    original_link = survey_qsf.os.link

    def competing_write(src, dst):
        report.write_text("other writer")
        return original_link(src, dst)

    monkeypatch.setattr(survey_qsf.os, "link", competing_write)
    result, envelope = invoke(source, tmp_path / "draft.ep", "--report", str(report))
    assert result.exit_code == 1
    assert envelope["error"]["code"] == "QSF_REPORT_WRITE_ERROR"
    assert report.read_text() == "other writer"
    assert not (tmp_path / "draft.ep").exists()


@pytest.mark.parametrize("strict", [False, True])
def test_captcha_writes_report_and_blocks_export(source, tmp_path, strict):
    from edsl import Survey

    data = json.loads(source.read_text())
    data["SurveyElements"][0]["Payload"].update(QuestionType="Captcha", Selector="V2")
    source.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="CAPTCHA.*QID2"):
        Survey.from_qsf(data, strict=strict)
    destination = tmp_path / "survey.ep"
    result, envelope = invoke(source, destination, *(["--strict"] if strict else []))
    assert result.exit_code == 5
    assert envelope["error"]["code"] == "QSF_HUMAN_VERIFICATION_REQUIRED"
    assert not destination.exists()
    document = json.loads((tmp_path / "survey.ep.qsf-report.json").read_text())
    finding, = [d for d in document["diagnostics"] if d["category"] == "human_verification"]
    assert finding["source_id"] == "QID2"
    assert "V2" in finding["message"]
    assert document["questions"][1] == dict(
        qid="QID2", block_id="BL_1", flow_id="FL_2", export_tag="feedback", edsl_names=["feedback"]
    )
    assert document["humanize_schema"] == {"questions": {"feedback": {"human_verification": "turnstile"}}}
    saved = Survey.from_dict(document["survey"])
    assert saved.questions[1].question_type == "survey_message"
    # A CAPTCHA definition outside the flow cannot appear to participants.
    data["SurveyElements"][2]["Payload"][0]["BlockElements"].pop()
    assert Survey.from_qsf(data).question_names == ["consent"]


def test_custom_captcha_requires_manual_translation():
    from edsl.interop.qsf import import_qsf

    data = instrument()
    data["SurveyElements"][0]["Payload"].update(QuestionType="Captcha", Selector="V1")
    report = import_qsf(data)
    assert report.humanize_schema is None
    assert report.questions[1]["edsl_names"] == []
    with pytest.raises(ValueError, match="CAPTCHA"):
        report.as_survey()


def test_single_child_draw_passes_strict_import(source, tmp_path):
    qsf = json.loads(source.read_text())
    flow = qsf["SurveyElements"][-1]["Payload"]
    flow["Flow"] = [
        {
            "Type": "BlockRandomizer",
            "FlowID": "FL_random",
            "SubSet": 1,
            "EvenPresentation": True,
            "Flow": flow["Flow"],
        }
    ]
    source.write_text(json.dumps(qsf))
    result, envelope = invoke(source, tmp_path / "draw.ep", "--strict")
    assert result.exit_code == 0 and not envelope["data"]["requires_review"]


def test_single_column_export_codes_in_cli_report(tmp_path):
    from tests.surveys.test_qsf_side_by_side import table

    data, _, _ = table()
    source = tmp_path / "table.qsf"
    source.write_text(json.dumps(data))
    result, _ = invoke(source, tmp_path / "table.ep")
    assert result.exit_code == 0
    report = json.loads((tmp_path / "table.ep.qsf-report.json").read_text())
    assert report["side_by_side"]["feedback"]["recodes"] == {"7": "0", "1": "-5"}


@pytest.mark.parametrize("suffix", ["png", "bmp"])
def test_versioned_graphic_in_archived_cli_report(source, tmp_path, suffix):
    from edsl import ScenarioList
    from PIL import Image
    import base64

    data = json.loads(source.read_text())
    q = dict(QuestionID="QID3", DataExportTag="archived_picture", QuestionType="DB", Selector="GRB",
             SubSelector="WOTXB", Graphics="IM_archive", GraphicVersion=2, QuestionText="",
             GraphicsDescription="Library picture")
    data["SurveyElements"].append(dict(Element="SQ", PrimaryAttribute="QID3", Payload=q))
    source.write_text(json.dumps(data))
    image = tmp_path / f"picture.{suffix}"
    Image.new("RGB", (5, 3), "purple").save(image)
    out = tmp_path / "draft.json"
    result, _ = invoke(source, out, "--include-archived-questions", "--graphic", "IM_archive@2", str(image))
    assert result.exit_code == 0, result.output
    report = json.loads((tmp_path / "draft.json.qsf-report.json").read_text())
    archive = report["archived_questions"]
    assert "scenario_list" not in report
    assert archive["scenario_list_method"] == "single_scenario"
    field = ScenarioList.from_dict(archive["scenario_list"])[0]["qsf_graphic_IM_archive_2"]
    assert field.mime_type == f"image/{suffix}"
    assert base64.b64decode(field.base64_string) == image.read_bytes()


def test_supplied_completion_library_is_written_to_humanize_report(source, tmp_path):
    qsf = json.loads(source.read_text())
    qsf["SurveyElements"][-1]["Payload"]["Flow"].append({
        "Type": "EndSurvey", "FlowID": "FL_done", "EndingType": "Advanced",
        "Options": {"SurveyTermination": "DisplayMessage", "EOSMessageLibrary": "UR_study", "EOSMessage": "MS_end"},
    })
    source.write_text(json.dumps(qsf))
    library = tmp_path / "library.json"
    library.write_text(json.dumps({"UR_study": {"MS_end": "Submitted.\nThank you."}}))
    dest = tmp_path / "study.ep"
    result, envelope = invoke(source, dest, "--completion-messages", str(library))
    assert result.exit_code == 0, result.output
    report = json.loads(Path(envelope["data"]["report"]["path"]).read_text())
    (step,) = report["flow_endings"]
    messages = report["humanize_schema"]["survey"]["completion_messages"]
    assert messages["by_question"] == {step["question"]: "Submitted.\nThank you."}


@pytest.mark.parametrize("outer_count, outer_balanced, count, inner_balanced, expected", [
    (2, True, 2, False, "mixed-nested-draws"),
    (2, True, 3, False, "balanced-section-shuffles"),
    (2, True, 2, True, None),
    (2, False, 2, True, None),
    (2, False, 3, False, None),
    (3, False, 2, False, None),
    (3, False, 3, False, "nested-shuffles"),
])
def test_nested_recipes_distinguish_selection_from_order(
    tmp_path, outer_count, outer_balanced, count, inner_balanced, expected
):
    from tests.surveys.test_qsf_block_subsets import nested_source

    source = tmp_path / "mixed.qsf"
    source.write_text(json.dumps(nested_source(outer_count, outer_balanced, count, inner_balanced)))
    destination = tmp_path / "mixed.ep"
    result, envelope = invoke(source, destination, "--allocation-scope", "products", "--strict")
    assert result.exit_code == 0, result.output
    shown = CliRunner().invoke(app, ["surveys", "show", str(destination)])
    assert shown.exit_code == 0, shown.output
    for data in [envelope["data"], json.loads(shown.output)["data"]]:
        for recipe in ("mixed-nested-draws", "balanced-section-shuffles", "nested-shuffles", "balanced-arms"):
            skill = "edsl-surveys" if recipe == "nested-shuffles" else "edsl-shared-state"
            command = f"ep skills show {skill} --reference references/{recipe}.md"
            assert (command in data["randomization_guides"]) == (recipe == expected)


@pytest.mark.parametrize("balanced", [True, False])
def test_randomized_exit_guidance_survives_import_and_reopen(tmp_path, balanced):
    from tests.surveys.test_qsf_randomized_endings import exits, randomizer, with_draw

    data = with_draw(randomizer(exits("choice"), SubSet=1, EvenPresentation=balanced))
    source, saved = tmp_path / "endings.qsf", tmp_path / "endings.ep"
    source.write_text(json.dumps(data))
    result, envelope = invoke(source, saved, "--allocation-scope", "study", "--strict")
    assert result.exit_code == 0, result.output
    shown = CliRunner().invoke(app, ["surveys", "show", str(saved)])
    assert shown.exit_code == 0, shown.output
    for data in [envelope["data"], json.loads(shown.output)["data"]]:
        assert ("ep skills show edsl-surveys --reference references/randomized-endings.md"
                in data["randomization_guides"])


def test_nested_block_samples_report_both_reservations_and_reopen(tmp_path):
    from tests.surveys.test_qsf_block_subsets import nested_source

    source = tmp_path / "nested.qsf"
    source.write_text(json.dumps(nested_source(2, True, 2, True)))
    destination = tmp_path / "nested.ep"
    result, envelope = invoke(source, destination, "--allocation-scope", "products", "--strict")
    assert result.exit_code == 0, result.output
    draws = {a["flow_id"]: a for a in envelope["data"]["allocations"]}
    assert set(draws) == {"FL_outer", "FL_inner"}
    assert draws["FL_inner"]["eligibility"] and not draws["FL_outer"]["eligibility"]
    survey = load_any_object(str(destination), expected_object_type="Survey")
    assert len(survey.question_order["block_order"]) == 2
    for spec in draws.values():
        assert spec["scope"] == "products" and spec["sample_size"] == 2
        assert spec["kind"] == "balanced_block_subset"
        gate, = survey._state_before_writes[spec["question"]]
        assert gate.state_id == spec["state_id"]

    shown = CliRunner().invoke(app, ["surveys", "show", str(destination)])
    assert shown.exit_code == 0, shown.output
    saved = json.loads(shown.output)["data"]["balanced_allocations"]
    assert {(d["question"], d["state_id"], d["sample_size"]) for d in saved} == {
        (spec["question"], spec["state_id"], 2) for spec in draws.values()
    }


def test_preview_replays_imported_choice_codes_after_option_randomization(source, tmp_path):
    data = json.loads(source.read_text())
    follow, earlier, blocks, _ = data["SurveyElements"]
    blocks["Payload"][0]["BlockElements"][0].pop("SkipLogic")
    earlier["Payload"]["Randomization"] = {"Type": "All"}
    earlier["Payload"]["RecodeValues"] = {"7": "007", "3": "-12"}
    follow["Payload"]["QuestionText"] = "Rating: [${q://QID1/SelectedChoicesRecode}]"
    source.write_text(json.dumps(data))
    destination = tmp_path / "rating.ep"
    result, _ = invoke(source, destination, "--strict")
    assert result.exit_code == 0, result.output
    for answers, code in [({"consent": "Oui"}, "007"), ({"consent": "Non"}, "-12"), ({}, "")]:
        result = CliRunner().invoke(app, [
            "surveys", "preview-prompt", str(destination), "feedback",
            "--answers", json.dumps(answers), "--expect-text", f"Rating: [{code}]",
            "--forbid-text", "SelectedChoicesRecode",
        ])
        assert result.exit_code == 0, result.output


def test_cli_balanced_stimulus_attaches_graphics_and_reports_fields(tmp_path):
    from PIL import Image
    from tests.surveys.test_qsf_treatment_prompts import treatment_source

    data, _ = treatment_source()
    path = tmp_path / "stimulus.qsf"
    path.write_text(json.dumps(data))
    options = ["--allocation-scope", "study", "--strict"]
    for key, color in [("IM_A", "red"), ("IM_B", "green")]:
        image = tmp_path / (key + ".png")
        Image.new("RGB", (3, 2), color).save(image)
        options.extend(["--graphic", key, str(image)])
    result, envelope = invoke(path, tmp_path / "stimulus.ep", *options)
    assert result.exit_code == 0, result.output
    summary = envelope["data"]
    assert summary["scenario_attachment"]["rows"] == 1
    assert "randomizer_flow_id" not in summary["scenario_attachment"]
    assert summary["allocations"][0]["prompt_fields"] == ["art", "description"]
    assert set(summary["allocations"][0]["fields"]) == {"art", "description", "group"}


def test_import_and_show_recognize_saved_group_positions(tmp_path):
    from tests.surveys.test_qsf_group_conditions import fixture

    raw, _, _ = fixture()
    path = tmp_path / "positions.qsf"
    path.write_text(json.dumps(raw))
    destination = tmp_path / "positions.ep"
    result, envelope = invoke(path, destination, "--allocation-scope", "study")
    assert result.exit_code == 0, result.output
    shown = CliRunner().invoke(app, ["surveys", "show", str(destination)])
    assert shown.exit_code == 0, shown.output
    guide = "ep skills show edsl-surveys --reference references/between-blocks.md"
    for data in (envelope["data"], json.loads(shown.output)["data"]):
        assert guide in data["randomization_guides"]
    (gate,) = envelope["data"]["block_precedence"]
    assert gate["source_qid"] == "QIDtrips" and gate["operator"] == "Empty"
    assert gate["source_block"] != gate["target_block"]


def test_shuffled_follow_up_guide_survives_qsf_import(tmp_path):
    from tests.surveys.test_qsf_constant_branches import shuffled_follow_up_source

    path = tmp_path / "groups.qsf"
    path.write_text(json.dumps(shuffled_follow_up_source()))
    destination = tmp_path / "groups.ep"
    # The display-only messages require a model context review. Check the draft.
    result, envelope = invoke(path, destination, "--allocation-scope", "study")
    assert result.exit_code == 0, result.output
    assert envelope["data"]["requires_review"]
    shown = CliRunner().invoke(app, ["surveys", "show", str(destination)])
    assert shown.exit_code == 0, shown.output
    guide = "ep skills show edsl-surveys --reference references/shuffled-follow-ups.md"
    assert guide in envelope["data"]["randomization_guides"]
    assert guide in json.loads(shown.output)["data"]["randomization_guides"]


@pytest.mark.parametrize("fields", [False, True])
def test_import_and_show_suggest_interleaved_rounds_for_separate_pools(tmp_path, fields):
    from tests.surveys.test_qsf_distinct_fields import source
    from tests.surveys.test_qsf_distinct_rounds import display_source

    raw, _ = source(True) if fields else display_source(((0, 1), (2, 3), (0, 1), (2, 3)))
    path = tmp_path / "stories.qsf"
    path.write_text(json.dumps(raw))
    destination = tmp_path / "stories.ep"
    result, envelope = invoke(path, destination, "--allocation-scope", "readers")
    assert result.exit_code == 0, result.output
    shown = CliRunner().invoke(app, ["surveys", "show", str(destination)])
    assert shown.exit_code == 0, shown.output
    guide = "ep skills show edsl-shared-state --reference references/interleaved-rounds.md"
    for data in (envelope["data"], json.loads(shown.output)["data"]):
        assert data["randomization_guides"][0] == guide


def test_show_distinguishes_uniform_and_balanced_rounds(tmp_path):
    from tests.surveys.test_qsf_distinct_rounds import source

    raw, _ = source()
    path = tmp_path / "rounds.qsf"
    path.write_text(json.dumps(raw))
    destination = tmp_path / "rounds.ep"
    result, envelope = invoke(path, destination, "--allocation-scope", "study", "--strict")
    assert result.exit_code == 0, result.output
    shown = CliRunner().invoke(app, ["surveys", "show", str(destination)])
    assert shown.exit_code == 0, shown.output
    guide = "ep skills show edsl-shared-state --reference references/distinct-rounds.md"
    imported = envelope["data"]
    saved = json.loads(shown.output)["data"]
    assert guide in imported["randomization_guides"]
    assert guide in saved["randomization_guides"]
    steps = saved["balanced_allocations"]
    assert {d["round_id"]: d["uniform"] for d in steps} == {
        a["round_id"]: not a["evenly"] for a in imported["allocations"]
    }
    assert len(steps) == 3 and len({d["state_id"] for d in steps}) == 1
    assert len({d["round_id"] for d in steps}) == 3
    assert sum(d["uniform"] for d in steps) == 1


def test_report_lists_absent_choices_in_live_display_conditions(tmp_path):
    from tests.surveys.test_qsf_constant_branches import absent_choice_source

    data, _ = absent_choice_source("display")
    source = tmp_path / "choices.qsf"
    source.write_text(json.dumps(data))
    result, envelope = invoke(source, tmp_path / "choices.ep", "--strict")
    assert result.exit_code == 0, result.output
    summary = envelope["data"]
    saved = json.loads(Path(summary["report"]["path"]).read_text())
    assert summary["inactive_choices"] == saved["inactive_choices"] == [
        {"flow_id": "FL_next", "qid": "QID1", "choice_id": "2", "display_qid": "QID2"}
    ]


def test_response_quality_requires_provider_review_in_summary_and_report(tmp_path):
    from tests.surveys.test_qsf_response_quality import VALID, screen

    source = tmp_path / "screen.qsf"
    source.write_text(json.dumps(screen()))
    destination = tmp_path / "screen.ep"
    result, envelope = invoke(source, destination)
    assert result.exit_code == 0, result.output
    assert envelope["data"]["requires_review"]
    assert envelope["data"]["response_quality_fields"] == list(VALID)
    report = json.loads((tmp_path / "screen.ep.qsf-report.json").read_text())
    assert report["response_quality_fields"] == list(VALID)
    assert report["humanize_schema"]["survey"]["response_quality_fields"] == list(VALID)
    strict = tmp_path / "strict.ep"
    result, _ = invoke(source, strict, "--strict")
    assert result.exit_code and not strict.exists()


def test_response_quality_options_are_visible_in_summary_and_sidecar(tmp_path):
    from tests.surveys.test_qsf_response_quality import provider_screen

    source = tmp_path / "screen.qsf"
    source.write_text(json.dumps(provider_screen()))
    result, envelope = invoke(source, tmp_path / "screen.ep")
    assert result.exit_code == 0, result.output
    options = envelope["data"]["response_quality_options"]
    assert options["Q_RecaptchaScore"] == "RecaptchaV3"
    assert options["Q_RelevantIDDuplicate"] == "RelevantID"
    report = json.loads((tmp_path / "screen.ep.qsf-report.json").read_text())
    assert report["response_quality_options"] == options


def test_country_alias_receipt_matches_humanize_provider(tmp_path):
    from tests.surveys.test_qsf_country import country_alias

    path = tmp_path / "alias.qsf"
    path.write_text(json.dumps(country_alias()))
    result, envelope = invoke(path, tmp_path / "country.ep")
    assert result.exit_code == 0, result.output
    report = json.loads((tmp_path / "country.ep.qsf-report.json").read_text())
    for obj in (envelope["data"], report):
        assert obj["country_code_field"] == report["humanize_schema"]["survey"]["country_code_field"]
        assert obj["country_branch_fields"] == {"residence": "loc://CountryName"}


def test_import_receipt_names_sources_of_live_followups(tmp_path):
    from tests.surveys.test_qsf_followup_pages import followups

    path = tmp_path / "followups.qsf"
    path.write_text(json.dumps(followups()))
    result, envelope = invoke(path, tmp_path / "followups.ep", "--strict")
    assert result.exit_code == 0, result.output
    assert envelope["data"]["in_page_sources"] == {
        "detail": ["screen"], "reason": ["screen", "detail"],
    }
    report = json.loads((tmp_path / "followups.ep.qsf-report.json").read_text())
    conditions = report["humanize_schema"]["survey"]["in_page_conditions"]
    assert conditions["reason"]["operator"] == "all"
    assert conditions["detail"] == {"source": "screen", "option": "Yes"}


def test_root_stop_keeps_source_and_reports_inactive_flow_ids(source, tmp_path):
    from tests.surveys.test_qsf_terminal_flow import stopped

    source.write_text(json.dumps(stopped()))
    out = tmp_path / "stopped.ep"
    result, receipt = invoke(source, out, "--strict", "--include-archived-questions")
    assert result.exit_code == 0, result.output
    report = json.loads((tmp_path / "stopped.ep.qsf-report.json").read_text())
    assert report["after_end_flow_ids"] == receipt["data"]["after_end_flow_ids"] == ["FL_1"]
    assert report["source"]["flow"]["children"][-1]["id"] == "FL_1"
    assert report["archived_questions"]["questions"][0]["qid"] == "QIDlater"
    assert "later" not in load_any_object(str(out), expected_object_type="Survey").question_names


@pytest.mark.parametrize("even,method", [(True, "balanced"), (False, "randomize")])
def test_scenario_draw_has_its_own_source_id(source, tmp_path, even, method):
    from tests.surveys.test_qsf_native_randomization import instrument, randomizer
    from tests.surveys.test_qsf_piped_writes import write

    data = instrument([["rating"]])
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    flow[:0] = [
        write(0, region="west"),
        randomizer([write(1, arm="A"), write(2, arm="B")],
                   name="FL_treatment", SubSet=1, EvenPresentation=even),
    ]
    source.write_text(json.dumps(data))
    result, receipt = invoke(source, tmp_path / "draw.ep", "--strict", "--allocation-scope", "study")
    assert result.exit_code == 0, result.output
    summary = receipt["data"]
    assert not summary["allocations"]
    attachment = summary["scenario_attachment"]
    assert attachment["rows"] == 2 and attachment["method"] == method
    assert attachment["randomizer_flow_id"] == "FL_treatment"
    report = json.loads((tmp_path / "draw.ep.qsf-report.json").read_text())
    fixed, draw = report["assignments"]
    assert not fixed.get("randomizer")
    assert draw["randomizer"] and draw["flow_id"] == attachment["randomizer_flow_id"]


def test_panel_lookup_shows_required_external_inputs_and_strict_review(source, tmp_path):
    from tests.surveys.test_qsf_panel_inputs import panel_source

    source.write_text(json.dumps(panel_source()))
    dest = tmp_path / "panel.ep"
    result, receipt = invoke(source, dest)
    assert result.exit_code == 0, result.output
    assert receipt["data"]["requires_review"]
    lookup, = receipt["data"]["panel_lookups"]
    assert lookup["verified_field"] == "qsf_panel_verified"
    assert lookup["declaration_placement"] == "child"
    assert lookup["recipient_fields"] == ["site", "detail"]
    report = json.loads((tmp_path / "panel.ep.qsf-report.json").read_text())
    assert lookup in report["assignments"]
    strict = tmp_path / "strict.ep"
    assert invoke(source, strict, "--strict")[0].exit_code == 5
    assert not strict.exists()


def test_import_shows_key_crosswalk(tmp_path):
    from tests.surveys.test_qsf_choice_keys import keyed_survey

    def invoke(*args):
        reply = CliRunner().invoke(app, ["surveys", *map(str, args)])
        assert reply.exit_code == 0, reply.output
        return json.loads(reply.output)["data"]

    src = tmp_path / "study.qsf"
    src.write_text(json.dumps(keyed_survey()))
    report = invoke("import-qsf", src, "--output", tmp_path / "study.ep")
    assert report["choice_keys"] == [{
        "kind": "choice_keys", "source_id": "QIDpick", "target": "pick",
        "keys": {"7": "choice_7", "2": "choice_2", "9": "choice_9"},
    }]


def test_reports_sparse_field_shuffle_before_a_balanced_draw(tmp_path):
    from tests.surveys.test_qsf_conditional_literals import shuffled_default

    source = tmp_path / "sites.qsf"
    source.write_text(json.dumps(shuffled_default(True)[0]))
    result, envelope = invoke(source, tmp_path / "sites.ep", "--allocation-scope", "sites")
    assert result.exit_code == 0, result.output
    data = envelope["data"]
    assert "ep skills show edsl-surveys --reference references/field-shuffles.md" in data["randomization_guides"]
    shuffle, = data["field_shuffles"]
    assert shuffle["flow_id"] == "FL_draw_0"
    assert shuffle["written_fields"] == {
        "FL_row_0_0": ["site", "enabled"], "FL_row_0_1": ["enabled"]
    }
    assignment = json.loads(Path(data["report"]["path"]).read_text())["assignments"][0]
    assert shuffle["write_order"] == assignment["write_order"]
    assert shuffle["fields"] == assignment["fields"]
    assert shuffle["fields"]["site"] != data["allocations"][0]["fields"]["site"]


def test_contact_inputs_visible_in_cli_and_require_review(tmp_path):
    from tests.surveys.test_qsf_recipient_scenarios import contact_source

    path = tmp_path / "study.qsf"
    path.write_text(json.dumps(contact_source()[0]))
    result, envelope = invoke(path, tmp_path / "study.ep")
    assert result.exit_code == 0, result.output
    summary = envelope["data"]
    assert summary["contact_inputs"] == {"site": "qsf_site"}
    assert summary["requires_review"]
    strict, _ = invoke(path, tmp_path / "review.ep", "--strict")
    assert strict.exit_code != 0


def test_saved_eligible_pool_matches_strict_import_report(tmp_path):
    from tests.surveys.test_qsf_stratified_allocation import eligible_source

    data = eligible_source()
    qsf = tmp_path / "eligible.qsf"
    qsf.write_text(json.dumps(data))
    saved = tmp_path / "eligible.ep"
    result, envelope = invoke(qsf, saved, "--allocation-scope", "services", "--strict")
    assert result.exit_code == 0, result.output
    (plan,) = envelope["data"]["allocations"]
    shown = CliRunner().invoke(app, ["surveys", "show", str(saved)])
    assert shown.exit_code == 0, shown.output
    (reservation,) = json.loads(shown.output)["data"]["balanced_allocations"]
    assert reservation["with_eligibility"] is True
    assert reservation["eligible_question"] == plan["eligible_question"]
    assert reservation["question"] == plan["question"]


def test_location_input_columns_are_explicit_and_reusable(tmp_path):
    from tests.surveys.test_qsf_native_randomization import instrument as build

    raw = build([["entry"], ["end"]])
    for element in raw["SurveyElements"][:2]:
        element["Payload"]["QuestionText"] = "Region ${loc://Region}."
    path = tmp_path / "location.qsf"
    path.write_text(json.dumps(raw))
    output = tmp_path / "survey.ep"
    result, envelope = invoke(path, output)
    assert result.exit_code == 0, result.output
    data = envelope["data"]
    assert data["requires_review"]
    assert data["location_inputs"] == {"Region": "qsf_location_region"}
    survey = load_any_object(str(output), expected_object_type="Survey")
    for row, expected in [({}, ""), ({"qsf_location_region": None}, ""),
                          ({"qsf_location_region": "{{ other }}"}, "{{ other }}")]:
        for question in survey.questions:
            assert question.render({"scenario": row}).question_text == "Region " + expected + "."


def test_repeated_shuffle_reports_ordered_source_to_answer_mapping(tmp_path):
    from tests.surveys.test_qsf_native_randomization import repeated_shuffle

    path = tmp_path / "repeats.qsf"
    path.write_text(json.dumps(repeated_shuffle()[0]))
    output = tmp_path / "survey.ep"
    result, envelope = invoke(path, output, "--strict")
    assert result.exit_code == 0, result.output
    plan, = envelope["data"]["placement_shuffles"]
    survey = load_any_object(str(output), expected_object_type="Survey")
    assert plan["source_placements"] == ["QIDa", "QIDb", "QIDc", "QIDa"]
    assert plan["questions"] == survey.question_names[:-1]
    assert len(set(plan["questions"])) == 4


@pytest.mark.parametrize("case", ["reference", "unused", "local", "empty"])
def test_import_names_only_placed_library_blocks_without_content(tmp_path, case):
    from tests.surveys.test_qsf_native_randomization import instrument as build

    data = build([["first"], ["second"]])
    block = data["SurveyElements"][-2]["Payload"][1]
    if case != "empty":
        block.update(ReferencedBlockID="BL_private", LibraryID="library")
    if case != "local":
        block.pop("BlockElements")
    if case == "unused":
        data["SurveyElements"][-1]["Payload"]["Flow"].pop()
    path = tmp_path / "external.qsf"
    path.write_text(json.dumps(data))
    result, envelope = invoke(path, tmp_path / "draft.ep")
    assert result.exit_code == 0, result.output
    summary = envelope["data"]
    assert summary["missing_library_blocks"] == (["BL_1"] if case == "reference" else [])
    if case == "reference":
        assert summary["requires_review"]


def test_block_draw_with_unresolved_prompt_is_a_draft(tmp_path):
    from tests.surveys.test_qsf_native_randomization import instrument, shuffle

    data = instrument()
    shuffle(data)
    data["SurveyElements"][0]["Payload"]["QuestionText"] = "${q://QIDmissing/ChoiceTextEntryValue}"
    source = tmp_path / "draft.qsf"
    source.write_text(json.dumps(data))
    result, receipt = invoke(source, tmp_path / "draft.ep")
    assert result.exit_code == 0, result.output
    assert receipt["data"]["requires_review"]
    assert receipt["data"]["block_question_reviews"] == [
        {"flow_id": "FL_order", "question_reviews": [{"qid": "QIDa1", "feature": "PipedText"}]}
    ]
    strict = tmp_path / "strict.ep"
    result, _ = invoke(source, strict, "--strict")
    assert result.exit_code != 0 and not strict.exists()


def test_import_reports_group_ids_and_distinct_answer_versions(tmp_path):
    from tests.surveys.test_qsf_native_randomization import instrument
    from tests.surveys.test_qsf_piped_writes import grouped_draw

    data = instrument((("before",), ("after",)))
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    flow.insert(0, grouped_draw("site"))
    flow.insert(2, grouped_draw("offer"))
    source = tmp_path / "versions.qsf"
    source.write_text(json.dumps(data))
    result, envelope = invoke(source, tmp_path / "versions.ep", "--strict")
    assert result.exit_code == 0, result.output
    first, second = envelope["data"]["field_shuffles"]
    assert first["written_fields"] == {f"site_{i}": ["code", "site"] for i in range(2)}
    assert second["written_fields"] == {f"offer_{i}": ["code", "offer"] for i in range(2)}
    assert first["fields"]["code"] != second["fields"]["code"]


@pytest.mark.parametrize("even", [True, False])
def test_mixed_page_reports_both_randomizers(tmp_path, even):
    from tests.surveys.test_qsf_independent_pools import mixed_page

    data, _ = mixed_page(even)
    path = tmp_path / "mixed.qsf"
    path.write_text(json.dumps(data))
    dest = tmp_path / "mixed.ep"
    result, receipt = invoke(path, dest, "--allocation-scope", "study")
    assert result.exit_code == 0, result.output
    sample, = receipt["data"]["sampled_page_shuffles"]
    assert set(sample["alternatives"]) == {"QIDintro", "QIDoutro"}
    assert "ep skills show edsl-surveys --reference references/page-slots.md" in receipt["data"]["randomization_guides"]
    if even:
        assert receipt["data"]["allocations"][0]["question"] == sample["question"]
    else:
        assert sample["draw"] and not receipt["data"]["allocations"]
    saved = CliRunner().invoke(app, ["surveys", "show", str(dest)])
    assert saved.exit_code == 0, saved.output
    order, = json.loads(saved.output)["data"]["question_order"]["blocks"]
    assert sample["companion_order"] == order["name"]
    assert order["questions"] == ["a", "b"]


def test_numeric_recipient_inputs_visible_in_cli(tmp_path):
    from tests.surveys.test_qsf_recipient_scenarios import numeric_source

    path = tmp_path / "counts.qsf"
    path.write_text(json.dumps(numeric_source()[0]))
    result, envelope = invoke(path, tmp_path / "counts.ep", "--strict")
    assert result.exit_code == 0, result.output
    assert envelope["data"]["numeric_recipient_inputs"] == {"visits": "qsf_visits"}


def test_balanced_group_retains_exact_recipient_keys_and_recommends_field_guide(tmp_path):
    from tests.surveys.test_qsf_stratified_allocation import field_and_block_source

    data, arms = field_and_block_source(False)
    for arm in arms:
        arm["Flow"][0]["EmbeddedData"].append(dict(Type="Recipient", Field="group = 1"))
    src = tmp_path / "groups.qsf"
    src.write_text(json.dumps(data))
    result, reply = invoke(src, tmp_path / "groups.ep", "--strict", "--allocation-scope", "study")
    assert result.exit_code == 0, result.output
    receipt = reply["data"]
    allocation, = receipt["allocations"]
    assert not allocation["fields_after_blocks"]
    assert "group = 1" in allocation["fields"] and "group" not in allocation["fields"]
    assert "group = 1" in receipt["recipient_inputs"]
    assert any(g.endswith("/assigned-block-fields.md") for g in receipt["randomization_guides"])


def test_uniform_group_export_reports_one_index_for_pages_and_trailing_writes(tmp_path):
    from tests.surveys.test_qsf_stratified_allocation import field_and_block_source

    data, arms = field_and_block_source(False)
    draw = data["SurveyElements"][-1]["Payload"]["Flow"][1]["Flow"][0]
    draw["EvenPresentation"] = False
    for arm in arms:
        arm["Flow"].reverse()
    src = tmp_path / "uniform.qsf"
    src.write_text(json.dumps(data))
    result, reply = invoke(src, tmp_path / "uniform.ep", "--strict")
    assert result.exit_code == 0, result.output
    receipt = reply["data"]
    assignment, = receipt["uniform_block_assignments"]
    assert assignment["fields_after_blocks"] is True
    assert assignment["draw"] != assignment["question"]
    assert not receipt["allocations"]
    assert [a["values"]["code"] for a in assignment["alternatives"]] == ["01", "02"]
    assert receipt["randomization_guides"][-1].endswith("/assigned-block-fields.md")


def test_eligible_draws_by_group_suggest_combined_guide_on_import_and_reopen(tmp_path):
    from tests.surveys.test_qsf_stratified_allocation import branch, source

    raw = source(nested=True)
    root = raw["SurveyElements"][-1]["Payload"]
    for group in root["Flow"][1:-1]:
        draw = group["Flow"][0]["Flow"][0]
        draw["Flow"] = [
            branch("QIDage", i, [block], f"FL_gate_{group['FlowID']}_{i}")
            for i, block in enumerate(draw["Flow"], 1)
        ]
        group["Flow"] = [draw]
    path = tmp_path / "groups.qsf"
    path.write_text(json.dumps(raw))
    dest = tmp_path / "groups.ep"
    result, reply = invoke(path, dest, "--allocation-scope", "study", "--strict")
    assert result.exit_code == 0, result.output
    shown = CliRunner().invoke(app, ["surveys", "show", str(dest)])
    assert shown.exit_code == 0, shown.output
    guide = "ep skills show edsl-shared-state --reference references/eligible-by-group.md"
    assert guide in reply["data"]["randomization_guides"]
    assert guide in json.loads(shown.output)["data"]["randomization_guides"]


@pytest.mark.parametrize("case", ["text", "choice", "matrix"])
def test_conditional_row_guide_available_on_import_and_reopen(tmp_path, case):
    from tests.surveys.test_qsf_selected_matrix_rows import grid_pair, make_grid
    from tests.surveys.test_qsf_conditional_rows import form

    path = tmp_path / "names.qsf"
    design = "conditional-matrix-rows" if case == "text" else "selected-matrix-rows"
    path.write_text(json.dumps({"text": form(), "choice": make_grid()[0], "matrix": grid_pair()[0]}[case]))
    dest = tmp_path / "names.ep"
    result, reply = invoke(path, dest)
    assert result.exit_code == 0, result.output
    shown = CliRunner().invoke(app, ["surveys", "show", str(dest)])
    assert shown.exit_code == 0, shown.output
    guide = f"ep skills show edsl-surveys --reference references/{design}.md"
    for data in (reply["data"], json.loads(shown.output)["data"]):
        assert guide in data["randomization_guides"]


def test_group_rank_import_recommends_rehearsal_and_keeps_export_names(tmp_path):
    from tests.surveys.test_qsf_group_rank import survey_source

    data, raw = survey_source()
    raw["VariableNaming"] = {"9": "leaf", "7": "rose", "2": "sky"}
    source = tmp_path / "cards.qsf"
    source.write_text(json.dumps(data))
    result, reply = invoke(source, tmp_path / "cards.ep")
    assert result.exit_code == 0, result.output
    info = reply["data"]
    assert any(s.endswith("references/group-rank.md") for s in info["randomization_guides"])
    report = json.loads(Path(info["report"]["path"]).read_text())
    assert report["group_ranks"]["consent"]["variable_names"] == raw["VariableNaming"]


def test_qsf_cli_exposes_exit_review_and_score_field_names(tmp_path):
    from tests.surveys.test_qsf_completion_redirects import redirect_survey, FINISH
    from tests.surveys.test_qsf_scored_fields import score_source

    source = tmp_path / "branch.qsf"
    data = redirect_survey()
    data["SurveyElements"][-1]["Payload"]["Flow"][1]["Flow"][0]["Options"] = {"Advanced": "true"}
    data["SurveyElements"].append({"Element": "SO", "Payload": {
        "SurveyTermination": "Redirect", "EOSRedirectURL": FINISH,
    }})
    source.write_text(json.dumps(data))
    result, reply = invoke(source, tmp_path / "redirect.ep", "--allocation-scope", "study")
    assert result.exit_code == 0, result.output
    info = reply["data"]
    assert info["requires_review"]
    assert info["score_exit_guide"].endswith("references/score-based-exits.md")
    marker, = info["redirects_to_review"]
    assert marker["flow_id"] == "FL_out"
    report = json.loads(Path(info["report"]["path"]).read_text())
    step = next(e for e in report["flow_endings"] if e["flow_id"] == "FL_out")
    assert step["question"] == marker["question"] and step["redirect_url"] is None

    source.write_text(json.dumps(score_source()))
    result, reply = invoke(source, tmp_path / "scores.ep")
    assert result.exit_code == 0, result.output
    score, = reply["data"]["score_fields"]
    assert score["flow_id"] == "FL_score" and set(score["fields"]) == {"score", "other"}
    assert reply["data"]["redirects_to_review"] == []


def test_excluded_placements_visible_in_cli_and_archive(tmp_path):
    from tests.surveys.test_qsf_excluded_slots import source

    path = tmp_path / "hidden.qsf"
    path.write_text(json.dumps(source()))
    result, envelope = invoke(path, tmp_path / "hidden.ep", "--strict", "--include-archived-questions")
    assert result.exit_code == 0, result.output
    data = envelope["data"]
    report = json.loads(Path(data["report"]["path"]).read_text())
    expected = [{"qid": "QIDexcluded", "block_id": "BL_1", "always_hidden": True}]
    assert data["excluded_question_placements"] == report["excluded_question_placements"] == expected
    hidden, = report["archived_questions"]["questions"]
    assert hidden["qid"] == "QIDexcluded"
    assert hidden["locations"] == [{"scope": "undisplayed", "block_id": "BL_1"}]


def test_selected_shuffles_link_to_last_page_guide(tmp_path):
    from tests.surveys.test_qsf_page_writes import nested

    path = tmp_path / "pages.qsf"
    path.write_text(json.dumps(nested()))
    dest = tmp_path / "pages.ep"
    result, reply = invoke(path, dest, "--allocation-scope", "example", "--strict")
    assert result.exit_code == 0, result.output
    draws = reply["data"]["shuffled_page_writes"]
    assert [p["flow_id"] for p in draws] == ["public", "private"]
    assert [arm["values"]["last_service"] for arm in draws[0]["arms"]] == ["bus", "rail"]
    shown = CliRunner().invoke(app, ["surveys", "show", str(dest)])
    assert shown.exit_code == 0, shown.output
    for data in (reply["data"], json.loads(shown.output)["data"]):
        assert "ep skills show edsl-surveys --reference references/last-eligible-page.md" in data["randomization_guides"]


@pytest.mark.parametrize("balanced", [False, True])
def test_conditional_arm_guide_survives_qsf_reopening(tmp_path, balanced):
    from tests.surveys.test_qsf_nested_permutations import nested, randomizer

    data, _ = nested()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    draw = flow[1]["Flow"][0]
    control = dict(flow[2], FlowID="FL_control")
    flow[1:] = [randomizer([draw, control], "FL_sample", SubSet=1, EvenPresentation=balanced)]
    path = tmp_path / "arms.qsf"
    path.write_text(json.dumps(data))
    dest = tmp_path / "arms.ep"
    result, reply = invoke(path, dest, "--allocation-scope", "example", "--strict")
    assert result.exit_code == 0, result.output
    shown = CliRunner().invoke(app, ["surveys", "show", str(dest)])
    assert shown.exit_code == 0, shown.output
    for summary in (reply["data"], json.loads(shown.output)["data"]):
        assert any(g.endswith("/conditional-arm-shuffles.md") for g in summary["randomization_guides"])


def test_budget_label_keys_and_guide_survive_reopening(tmp_path):
    from tests.surveys.test_qsf_budget_labels import source

    path = tmp_path / "budget.qsf"
    path.write_text(json.dumps(source()))
    dest = tmp_path / "budget.ep"
    result, reply = invoke(path, dest)
    assert result.exit_code == 0, result.output
    assert reply["data"]["choice_keys"][0]["keys"] == {"9": "choice_9", "2": "choice_2"}
    shown = CliRunner().invoke(app, ["surveys", "show", str(dest)])
    assert shown.exit_code == 0, shown.output
    for data in (reply["data"], json.loads(shown.output)["data"]):
        assert data["labelled_budgets"] == ["allocate"]
        assert data["budget_label_guide"].endswith("/budget-labels.md")


def test_no_record_exit_reports_discard_and_guide(tmp_path):
    import re
    import runpy
    from tests.surveys.test_qsf_discard import screening

    data, _ = screening()
    path = tmp_path / "discard.qsf"
    path.write_text(json.dumps(data))
    result, body = invoke(path, tmp_path / "screen.ep", "--allocation-scope", "visits", "--strict")
    assert result.exit_code == 0, result.output
    markers = body["data"]["discard_on_exit"]
    assert len(markers) == 2
    assert any(w["code"] == "QSF_DISCARD_ON_EXIT" and w["questions"] == markers for w in body["warnings"])
    runner = CliRunner()
    reply = runner.invoke(app, body["data"]["discard_guide"].split()[1:])
    assert reply.exit_code == 0, reply.output
    guide = json.loads(reply.output)["data"]["files"][0]["content"]
    code, = re.findall(r"```python\n(.*?)\n```", guide, re.S)
    with runner.isolated_filesystem(temp_dir=tmp_path):
        Path("visits.py").write_text(code)
        runpy.run_path("visits.py")
        command, = re.findall(r"^ep humanize .*", guide, re.M)
        checked = runner.invoke(app, command.split()[1:])
        assert checked.exit_code == 0, checked.output


def test_screened_draw_recipe_survives_import_and_reload(tmp_path):
    from tests.surveys.test_qsf_nested_permutations import screened_draw

    source = tmp_path / "condition.qsf"
    source.write_text(json.dumps(screened_draw()[0]))
    output = tmp_path / "condition.ep"
    guide = "ep skills show edsl-surveys --reference references/screened-draws.md"
    result, receipt = invoke(source, output, "--strict")
    assert result.exit_code == 0, result.output
    assert guide in receipt["data"]["randomization_guides"]
    result = CliRunner().invoke(app, ["surveys", "show", str(output)])
    assert guide in json.loads(result.output)["data"]["randomization_guides"]


def test_one_balanced_draw_inside_a_branch_links_to_single_reservation_guide(tmp_path):
    from tests.surveys.test_qsf_stratified_allocation import source

    data = source()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    flow[1:-1] = [flow[1]]
    path = tmp_path / "visits.qsf"
    path.write_text(json.dumps(data))
    output = tmp_path / "visits.ep"
    result, receipt = invoke(path, output, "--allocation-scope", "visits", "--strict")
    assert result.exit_code == 0, result.output
    result = CliRunner().invoke(app, ["surveys", "show", str(output)])
    assert result.exit_code == 0, result.output
    for summary in (receipt["data"], json.loads(result.output)["data"]):
        guides = summary["randomization_guides"]
        assert "ep skills show edsl-shared-state --reference references/balanced-arms.md" in guides
        assert not any("balanced-randomizers.md" in cmd for cmd in guides)


def test_score_replacement_guide_builds_and_checks_both_routes(tmp_path, monkeypatch):
    import re
    import shlex
    from tests.surveys.test_qsf_scored_fields import replaced_score

    monkeypatch.chdir(tmp_path)
    path = tmp_path / "score.qsf"
    path.write_text(json.dumps(replaced_score()))
    result, reply = invoke(path, tmp_path / "imported.ep")
    assert result.exit_code == 0, result.output
    info = reply["data"]
    update, = info["score_replacements"]
    assert update["fields"] == {"score": "qsf_score_2"}
    assert update["condition_question"] == "qsf_branch_taken"
    shown = CliRunner().invoke(app, shlex.split(info["score_replacement_guide"])[1:])
    assert shown.exit_code == 0, shown.output
    content = json.loads(shown.output)["data"]["files"][0]["content"]
    build, check = re.findall(r"```python\n(.*?)\n```", content, re.S)
    exec(build, {})
    exec(check, {})


def test_budget_shuffle_guide_and_source_ids(tmp_path):
    from tests.surveys.test_qsf_budget_labels import shuffled_budget

    data, _ = shuffled_budget()
    path = tmp_path / "budget.qsf"
    path.write_text(json.dumps(data))
    dest = tmp_path / "budget.ep"
    result, reply = invoke(path, dest)
    assert result.exit_code == 0, result.output
    assert reply["data"]["choice_keys"][0]["keys"] == {"9": "choice_9", "2": "choice_2"}
    shown = CliRunner().invoke(app, ["surveys", "show", str(dest)])
    assert shown.exit_code == 0, shown.output
    for summary in (reply["data"], json.loads(shown.output)["data"]):
        assert summary["randomization_guides"][0].endswith("/shuffled-budgets.md")


@pytest.mark.parametrize("locator", ["SelectedChoices", "UnselectedChoices"])
def test_answer_dependent_samples_link_to_recipe_on_import_and_reopen(tmp_path, locator):
    from tests.surveys.test_qsf_loop_rows import subset_loop

    source = tmp_path / "drinks.qsf"
    source.write_text(json.dumps(subset_loop(locator)))
    saved = tmp_path / "drinks.ep"
    result, reply = invoke(source, saved, "--strict")
    assert result.exit_code == 0, result.output
    shown = CliRunner().invoke(app, ["surveys", "show", str(saved)])
    assert shown.exit_code == 0, shown.output
    for data in (reply["data"], json.loads(shown.output)["data"]):
        assert data["randomization_guides"][0].endswith("/eligible-loop-sample.md")


def test_fixed_pool_sample_does_not_suggest_answer_filter(tmp_path):
    from tests.surveys.test_qsf_loop_rows import source as static_loop

    data = static_loop("Subset")
    data["SurveyElements"][2]["Payload"][0]["Options"]["LoopingOptions"]["TotalRandSubset"] = "1"
    path = tmp_path / "fixed.qsf"
    path.write_text(json.dumps(data))
    result, reply = invoke(path, tmp_path / "fixed.ep", "--strict")
    assert result.exit_code == 0, result.output
    assert not any(
        cmd.endswith("/eligible-loop-sample.md")
        for cmd in reply["data"]["randomization_guides"]
    )


@pytest.mark.parametrize("size", [0, 1])
def test_qsf_balanced_question_bank_reports_membership_and_display_order(tmp_path, size):
    from tests.surveys.test_qsf_balanced_allocation import balanced_questions

    path = tmp_path / "bank.qsf"
    path.write_text(json.dumps(balanced_questions(size)))
    dest = tmp_path / "bank.ep"
    result, receipt = invoke(path, dest, "--allocation-scope", "study", "--strict")
    assert result.exit_code == 0, result.output
    sample, = receipt["data"]["sampled_page_shuffles"]
    assert sample["sample_size"] == 2
    assert sample["question"] == receipt["data"]["allocations"][0]["question"]
    if size:
        assert sample["slot_pages"] == [["a"], ["ab"], ["c"]]
    else:
        assert sample["page_questions"] == ["intro", "a", "ab", "c", "outro"]
    saved = CliRunner().invoke(app, ["surveys", "show", str(dest)])
    assert saved.exit_code == 0, saved.output
    details = json.loads(saved.output)["data"]
    command = "ep skills show edsl-shared-state --reference references/balanced-question-samples.md"
    for view in [receipt["data"], details]:
        assert view["randomization_guides"][0] == command
    policy, = details["question_order"]["blocks"]
    assert policy["name"] == sample["companion_order"]
    assert policy["questions"] == ["a", "ab", "c"]


def test_import_reports_single_surviving_subset_member(tmp_path):
    from tests.surveys.test_qsf_native_randomization import instrument, set_options

    data = instrument([("left",), ("end",)])
    set_options(data, ["left", "99"], size=1)
    path = tmp_path / "edited.qsf"
    path.write_text(json.dumps(data))
    result, envelope = invoke(path, tmp_path / "edited.ep", "--strict")
    assert result.exit_code == 0, result.output
    assert envelope["data"]["recovered_question_orders"] == [
        {"flow_id": "FL_0", "block_id": "BL_0", "removed_subset_id": "QID99"}
    ]


def test_qsf_picture_card_guide_and_bindings(tmp_path):
    from tests.surveys.test_qsf_group_rank import _picture_task

    data, _ = _picture_task(tmp_path)
    source = tmp_path / "cards.qsf"
    source.write_text(json.dumps(data))
    result, envelope = invoke(source, tmp_path / "cards.ep", "--strict", "--graphic",
                              "IM_shape@2", str(tmp_path / "shape.png"))
    assert result.exit_code == 0, result.output
    summary = envelope["data"]
    assert "Private title" not in result.output
    assert summary["choice_images"]["sort"]["card_9"] == {
        "field": "qsf_graphic_IM_shape_2", "show_label": False,
    }
    assert "ep skills show edsl-surveys --reference references/image-cards.md" in summary["randomization_guides"]


def test_explicit_card_url_maps_only_to_the_supplied_local_file(tmp_path):
    from tests.surveys.test_qsf_group_rank import _inline_deck

    data, files = _inline_deck(tmp_path)
    source = tmp_path / "input.qsf"
    source.write_text(json.dumps(data))
    out = tmp_path / "cards.ep"
    result, _ = invoke(source, out, "--strict")
    assert result.exit_code != 0 and not out.exists()
    url, = files
    result, envelope = invoke(source, tmp_path / "bound.ep", "--strict", "--graphic", url, str(tmp_path / "shape.png"))
    assert result.exit_code == 0, result.output
    assert envelope["data"]["choice_images"]["sort"]["card_9"]["width"] == 90


def test_form_grids_cli_lists_source_keys_and_guidance(tmp_path):
    from tests.surveys.test_qsf_form_grids import grids

    path = tmp_path / "places.qsf"
    path.write_text(json.dumps(grids()))
    result, envelope = invoke(path, tmp_path / "places.ep")
    assert result.exit_code == 0, result.output
    data = envelope["data"]
    assert data["matrix_column_keys"] == {"activities": ["column_3", "column_5", "column_1", "column_8"]}
    assert data["exclusive_matrix_options"] == {"activities": ["column_1", "column_8"]}
    assert sum("conditional-matrix-rows" in cmd for cmd in data["randomization_guides"]) == 1


def test_matrix_summary_identifies_exclusive_columns(tmp_path):
    from tests.surveys.test_qsf_import import instrument

    data = instrument()
    data["SurveyElements"][0]["Payload"].update(
        QuestionType="Matrix", Selector="Likert", SubSelector="MultipleAnswer",
        Choices={"1": {"Display": "Breakfast"}, "2": {"Display": "Dinner"}},
        Answers={"3": {"Display": "Tea"}, "7": {"Display": "Neither", "ExclusiveAnswer": True}},
    )
    path = tmp_path / "food.qsf"
    path.write_text(json.dumps(data))
    result, envelope = invoke(path, tmp_path / "food.ep")
    assert result.exit_code == 0, result.output
    report = json.loads((tmp_path / "food.ep.qsf-report.json").read_text())
    expected = {"feedback": ["Neither"]}
    assert envelope["data"]["exclusive_matrix_options"] == report["exclusive_matrix_options"] == expected


def test_matrix_carry_summary_matches_saved_row_map(tmp_path):
    from tests.surveys.test_qsf_matrix_carry import slider_grid

    source = tmp_path / "rows.qsf"
    source.write_text(json.dumps(slider_grid()))
    result, envelope = invoke(source, tmp_path / "rows.ep")
    assert result.exit_code == 0, result.output
    report = json.loads((tmp_path / "rows.ep.qsf-report.json").read_text())
    assert envelope["data"]["carried_matrix_rows"] == report["carried_matrix_rows"] == [{
        "source_id": "QIDused", "qid": "QIDrate", "answer_id": "7", "selected": True,
        "rows": {"8": "rate_x8", "3": "rate_x3"},
    }]


def test_cli_identifies_shuffled_treatment_allocators(tmp_path):
    from tests.surveys.test_qsf_shuffled_treatments import source

    path = tmp_path / "treatments.qsf"
    path.write_text(json.dumps(source()))
    result, envelope = invoke(path, tmp_path / "treatments.ep", "--allocation-scope", "sections")
    assert result.exit_code == 0, result.output
    data = envelope["data"]
    order, = data["shuffled_treatments"]
    assert set(order["treatment_sections"]) == {"FL_site", "FL_parent"}
    draws = {row["flow_id"] for row in data["allocations"]}
    assert draws == {"FL_site", "FL_parent", "FL_child0", "FL_child1"}
    assert any(g.endswith("/independent-samples.md") for g in data["randomization_guides"])


def test_qsf_table_pictures_require_files_and_report_column_keys(tmp_path):
    from tests.surveys.test_qsf_side_by_side import picture_table

    data, _, _ = picture_table(tmp_path)
    source = tmp_path / "table.qsf"
    source.write_text(json.dumps(data))
    dest = tmp_path / "table.ep"
    left = ("--graphic", "IM_left", str(tmp_path / "IM_left.png"))
    result, _ = invoke(source, dest, "--strict", *left)
    assert result.exit_code != 0 and not dest.exists()
    result, envelope = invoke(source, tmp_path / "ready.ep", "--strict", *left, "--graphic", "IM_right",
                              str(tmp_path / "IM_right.png"))
    assert result.exit_code == 0, result.output
    assert envelope["data"]["picture_tables"] == {"feedback": ["4", "9"]}


def test_qsf_shared_table_row_draw_and_guide(tmp_path):
    from tests.surveys.test_qsf_side_by_side import table

    data, raw, col = table()
    raw["AdditionalQuestions"]["9"] = dict(col, QuestionID="QID2#9")
    raw.update(NumberOfQuestions=2, Randomization={"Type": "All"})
    source = tmp_path / "table.qsf"
    source.write_text(json.dumps(data))
    result, envelope = invoke(source, tmp_path / "table.ep", "--strict")
    assert result.exit_code == 0, result.output
    assert envelope["data"]["shuffled_tables"] == ["feedback"]
    assert "ep skills show edsl-surveys --reference references/matrix-rows.md" in envelope["data"]["randomization_guides"]


def test_qsf_arithmetic_sources_and_guide(tmp_path):
    from tests.surveys.test_qsf_field_math import ratio_source

    source = tmp_path / "math.qsf"
    source.write_text(json.dumps(ratio_source()[0]))
    result, envelope = invoke(source, tmp_path / "math.ep", "--strict")
    assert result.exit_code == 0, result.output
    row, = envelope["data"]["field_calculations"]
    assert row["operands"]["difference"] == {"q://QID1/TotalSum": "a", "q://QID2/TotalSum": "b"}
    assert "qualtrics-migration.md" in envelope["data"]["field_calculation_guide"]


def test_qsf_reading_passage_counts(tmp_path):
    from tests.surveys.test_qsf_import import choice_free_passage

    data, raw = choice_free_passage()
    raw["QuestionText"] = '<a href="https://example.org/paper">Read the study</a>'
    source = tmp_path / "reference.qsf"
    source.write_text(json.dumps(data))
    result, envelope = invoke(source, tmp_path / "reference.ep")
    assert result.exit_code == 0, result.output
    assert envelope["data"]["reading_passages"] == {"consent": {"pictures": 0, "links": 1}}
    assert "qualtrics-migration.md" in envelope["data"]["passage_guide"]


def test_cli_shows_starting_groups_and_card_details(tmp_path):
    from tests.surveys.test_qsf_group_rank import write_in_deck

    source = tmp_path / "cards.qsf"
    source.write_text(json.dumps(write_in_deck()[0]))
    result, reply = invoke(source, tmp_path / "cards.ep", "--strict")
    assert result.exit_code == 0, result.output
    info = reply["data"]
    assert info["ranked_write_ins"]["consent"] == {"Blue": "optional", "Other:": "required"}
    assert info["initial_groups"]["consent"] == {"A": ["Blue"], "B": ["Red"]}
    assert info["group_rank_guide"].endswith("references/group-rank.md")


def test_cli_distinguishes_empty_actions_from_a_question_on_a_later_page(source, tmp_path):
    from tests.surveys.test_qsf_constant_branches import future_gate

    data, _ = future_gate()
    data["SurveyElements"][3]["Payload"]["Flow"].insert(0, dict(
        Type="Branch", FlowID="FL_empty", BranchLogic={"Type": "BooleanExpression"},
    ))
    source.write_text(json.dumps(data))
    result, envelope = invoke(source, tmp_path / "plan.ep")
    assert result.exit_code == 0, result.output
    assert envelope["data"]["empty_branches"] == ["FL_empty"]
    assert envelope["data"]["inactive_branch_sources"] == [dict(
        flow_id="FL_gate", qid="QID99", definition_present=True,
        operator="Selected", reason="before_first_placement",
    )]


def test_service_inputs_report_provider_columns_without_request_details(tmp_path):
    from tests.surveys.test_qsf_service_inputs import service_source

    path = tmp_path / "service.qsf"
    path.write_text(json.dumps(service_source()[0]))
    result, envelope = invoke(path, tmp_path / "service.ep")
    assert result.exit_code == 0, result.output
    plan, = envelope["data"]["service_inputs"]
    assert plan["scenario_fields"] == {"site": "qsf_service_site"}
    assert plan["response_keys"] == {"site": "decision"}
    assert "private" not in json.dumps(plan)
    assert envelope["data"]["requires_review"]
    strict, _ = invoke(path, tmp_path / "strict.ep", "--strict")
    assert strict.exit_code != 0


def test_location_map_cli_keeps_exact_provider_codes(tmp_path):
    from tests.surveys.test_qsf_location_maps import map_source

    path = tmp_path / "map.qsf"
    path.write_text(json.dumps(map_source()[0]))
    result, envelope = invoke(path, tmp_path / "map.ep")
    assert result.exit_code == 0, result.output
    summary = envelope["data"]
    area, = summary["location_maps"]
    assert area == dict(field="qsf_location_match", country="US", regions=["OR", "WA"], metro_codes=["511"])
    assert json.loads(Path(summary["report"]["path"]).read_text())["location_maps"] == [area]


def test_library_survey_and_adjacent_literal_report(tmp_path):
    from tests.surveys.test_qsf_constant_branches import after_library

    path = tmp_path / "external.qsf"
    path.write_text(json.dumps(after_library()))
    result, envelope = invoke(path, tmp_path / "draft.ep")
    assert result.exit_code == 0, result.output
    summary = envelope["data"]
    assert summary["requires_review"]
    assert summary["missing_library_surveys"] == ["FL_library"]
    assert summary["adjacent_field_branches"] == [{
        "kind": "adjacent_field_branch", "source_id": "FL_write", "flow_id": "FL_read",
        "read_fields": ["Group"], "expression": "True",
    }]


def test_service_request_fields_have_a_guide_and_no_request_payload(tmp_path):
    import shlex
    from tests.surveys.test_qsf_service_inputs import lookup_source

    path = tmp_path / "lookup.qsf"
    path.write_text(json.dumps(lookup_source()[0]))
    result, envelope = invoke(path, tmp_path / "lookup.ep")
    assert result.exit_code == 0, result.output
    plan, = envelope["data"]["service_inputs"]
    assert plan["expected_fields"].keys() == plan["request_fields"].keys() == {"member"}
    assert "secret" not in json.dumps(plan)
    command = shlex.split(envelope["data"]["service_input_guide"])
    guide = CliRunner().invoke(app, command[1:])
    assert guide.exit_code == 0, guide.output
    assert "expected_fields" in guide.output and "allow_empty" in guide.output


def test_v1_captcha_replaces_only_the_transcription_request(source, tmp_path):
    from edsl import Survey
    from edsl.interop.qsf import import_qsf

    data = json.loads(source.read_text())
    html = ("<strong>Welcome.</strong> Please type the letters and digits shown in the image. "
            "(Reload if unreadable.) Your answers are anonymous.")
    data["SurveyElements"][0]["Payload"].update(
        QuestionType="Captcha", Selector="V1", QuestionText=html,
    )
    source.write_text(json.dumps(data))
    result, envelope = invoke(source, tmp_path / "study.ep")
    assert result.exit_code == 5
    assert envelope["error"]["code"] == "QSF_HUMAN_VERIFICATION_REQUIRED"
    assert not (tmp_path / "study.ep").exists()
    saved = json.loads((tmp_path / "study.ep.qsf-report.json").read_text())
    assert saved["humanize_schema"]["questions"]["feedback"] == {"human_verification": "turnstile"}
    survey = Survey.from_dict(saved["survey"])
    prompt = survey["feedback"].question_text
    assert prompt == "Welcome. Please complete the verification. Your answers are anonymous."
    assert saved["questions"][1]["verification_prompt"] == {
        "selector": "V1", "original": html, "replacement": prompt,
    }
    with pytest.raises(ValueError, match="CAPTCHA"):
        import_qsf(data).as_survey()


@pytest.mark.parametrize("change", [
    {"QuestionJS": "custom"}, {"Validation": {"Settings": {"Type": "Custom"}}},
    {"Language": {"DE": {"QuestionText": "Test"}}}, {"Configuration": {"custom": 1}},
    {"Choices": {"1": {"Display": "other"}}}, {"QuestionText_Unsafe": "different"},
    {"QuestionText": "Enter the number from your receipt."},
    {"QuestionText": "Enter the number."},
    {"QuestionText": "Enter the text below. <img src='extra'>"},
    {"QuestionText": "Enter the text below. ${e://Field/details}"},
    {"QuestionText": "Enter the characters shown. Refresh to restart."},
    {"QuestionText": "Enter the words you see. Type the digits in the picture."},
])
def test_unsupported_v1_still_blocks_humanize(change):
    from edsl.interop.qsf import import_qsf

    data = instrument()
    raw = data["SurveyElements"][0]["Payload"]
    raw.update(QuestionType="Captcha", Selector="V1", QuestionText="Enter the characters below.")
    raw.update(change)
    report = import_qsf(data)
    assert report.captcha_ids == ["QID2"]
    assert report.humanize_schema is None
    assert not report.questions[1]["edsl_names"]


def test_v1_archive_keeps_verification_separate():
    from edsl.interop.qsf import import_qsf

    data = instrument()
    data["SurveyElements"][0]["Payload"].update(
        QuestionType="Captcha", Selector="V1",
        QuestionText="Before continuing, enter the words or numbers you see in the box below.",
    )
    blocks = data["SurveyElements"][2]["Payload"]
    blocks.append(dict(ID="BL_old", Type="Trash", BlockElements=[blocks[0]["BlockElements"].pop()]))
    report = import_qsf(data, include_archived_questions=True)
    assert not report.captcha_ids
    assert "feedback" not in report.survey.question_names
    bank = report.archived_questions
    assert bank.survey["feedback"].question_text == "Before continuing, complete the verification."
    assert bank.humanize_schema["questions"]["feedback"] == {"human_verification": "turnstile"}


def test_graphic_caption_languages_in_cli_and_report(source, tmp_path):
    from PIL import Image

    data = json.loads(source.read_text())
    data["SurveyEntry"]["SurveyLanguage"] = "EN"
    data["SurveyElements"][0]["Payload"].update(
        QuestionType="DB", Selector="GRB", SubSelector="WTXB", Graphics="IM_map",
        QuestionText="Map", Language={"FR": {"QuestionText": "Carte"}},
    )
    source.write_text(json.dumps(data))
    image = tmp_path / "map.png"
    Image.new("RGB", (4, 3), "green").save(image)
    result, receipt = invoke(source, tmp_path / "draft.json", "--graphic", "IM_map", str(image))
    assert result.exit_code == 0, result.output
    assert receipt["data"]["graphic_caption_languages"] == [
        dict(qid="QID2", question="feedback", primary="EN", languages=["EN", "FR"], field="qsf_graphic_IM_map")
    ]
    report = json.loads((tmp_path / "draft.json.qsf-report.json").read_text())
    assert report["questions"][-1]["graphic_caption_languages"]["texts"] == {"EN": "Map", "FR": "Carte"}
