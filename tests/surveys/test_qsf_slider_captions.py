"""QSF slider captions survive serialization, edits, and repeated display."""

import json
from copy import deepcopy

from click.testing import CliRunner
import pytest

from edsl import QuestionNumerical, Survey
from edsl.__main__ import app
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_entry_conditions import source
from tests.surveys.test_qsf_native_randomization import instrument
from tests.surveys.test_qsf_passage_pipes import passage
from tests.surveys.test_qsf_side_by_side import picture_table
from tests.surveys.test_qsf_slider_row_order import slider_source


def scale(text, *, scenario=False, archived=False):
    data = passage(archived) if scenario else instrument([["1"], ["read"]])
    elements = data["SurveyElements"]
    if not scenario:
        validation = source("GreaterThan", "0", numeric=True)["SurveyElements"][0]["Payload"]["Validation"]
        elements[0]["Payload"].update(Validation=validation, DataExportTag="amount")
    question = elements[0 if scenario else 1]["Payload"]
    question.update(
        QuestionType="Slider", Selector="HSLIDER", QuestionText="Rate",
        Choices={"8": {"Display": "Result"}}, ChoiceOrder=[8],
        Configuration={"CSSliderMin": 0, "CSSliderMax": 100, "NumDecimals": 0},
        Labels={"12": {"Display": "High"}, "4": {"Display": text}},
    )
    return data


def test_prior_numerical_caption_and_cli(tmp_path):
    data = scale("${q://QID1/ChoiceTextEntryValue}")
    report = import_qsf(data)
    item = Survey.from_dict(report.survey.to_dict())["read"]
    assert item.parameters == {"amount"}
    assert item.render({"amount": dict(answer=3.5, entered_text="003.50")}).scale_labels == ["003.50", "High"]
    assert item.render({"amount": dict(answer=0)}).scale_labels == ["0", "High"]
    assert item.render({}).scale_labels == ["", "High"]
    path = tmp_path / "test.qsf"
    path.write_text(json.dumps(data))
    result = CliRunner().invoke(app, ["surveys", "import-qsf", str(path), "--output", str(tmp_path / "out.ep")])
    assert result.exit_code == 0, result.output
    info = json.loads(result.output)["data"]["slider_captions"]["read"]
    assert info["positions"] == 2 and "amount.answer" in info["inputs"]


@pytest.mark.parametrize("archived", [False, True])
def test_formatted_field_captions(archived):
    data = scale(
        '<span style="font-size:22px"><b>Group<br>${e://Field/subject}</b></span>',
        scenario=True, archived=archived,
    )
    report = import_qsf(data, include_archived_questions=True)
    bank = report.archived_questions if archived else report
    item = Survey.from_dict(bank.survey.to_dict())["read"]
    fmt = bank.slider_settings["read"]["format"]
    assert fmt["labels"][0][0]["children"][0]["children"] == ["", {"tag": "br"}, ""]
    assert "font-size: 22px;" in bank.message_css["read"]
    for value in ["A", "{{ 7 * 7 }}", "<i>text</i>"]:
        rendered = item.render({"scenario": {"subject": value}})
        assert rendered.scale_labels == [["Group", "\n", value], "High"]


@pytest.mark.parametrize("caption", [
    "${q://QID2/ChoiceTextEntryValue}", "${e://Field/unknown}",
    '<span title="${q://QID1/ChoiceTextEntryValue}">X</span>',
    "QsfScaleSlot0Z${q://QID1/ChoiceTextEntryValue}", "${q://QID1/ChoiceTextEntryValue}{{ secret }}",
])
def test_invalid_caption_must_not_look_like_a_working_slider(caption):
    report = import_qsf(scale(caption))
    assert not report.slider_settings
    assert any(d.feature == "Slider" for d in report.diagnostics)


def test_future_answer_is_not_used():
    data = scale("${q://QID1/ChoiceTextEntryValue}")
    data["SurveyElements"][-1]["Payload"]["Flow"].reverse()
    assert not import_qsf(data).slider_settings


def test_picture_ticks_keep_order_and_reuse_files(tmp_path):
    data = slider_source({"Type": "All"})
    raw = data["SurveyElements"][1]["Payload"]
    raw["Labels"] = {
        "10": {"Display": '<img src="https://example.qualtrics.com/CP/Graphic.php?IM=IM_right" alt="B">'},
        "2": {"Display": '<img src="https://example.qualtrics.com/CP/Graphic.php?IM=IM_left" style="width:60px;float:left;">'},
    }
    _, _, files = picture_table(tmp_path)
    before = deepcopy(data)
    report = import_qsf(data, graphics=files)
    assert data == before
    saved = Survey.from_dict(report.survey.to_dict())
    assert len(report.slider_settings) == 3
    for name, settings in report.slider_settings.items():
        (first,), (second,) = settings["format"]["labels"]
        assert first["width"] == 60 and second["alt"] == "B"
        assert report.scenario_list[0][first["field"]].base64_string == files["IM_left", ""].base64_string
        assert saved[name].question_text.index(first["field"]) < saved[name].question_text.index(second["field"])
        assert "float: left" in report.message_css[name]
        assert settings["prompt_content"] == [saved[name].question_text.split("\n\n!")[0]]
    missing = import_qsf(data, graphics={("IM_left", ""): files["IM_left", ""]})
    assert not missing.slider_settings and missing.scenario_list is None


def test_native_scale_labels_are_opt_in_and_do_not_affect_numerical_validation():
    q = QuestionNumerical(question_name="size", question_text="Rate", min_value=0, max_value=10)
    assert "scale_labels" not in q.to_dict()
    q.scale_labels = ["None", "{{ scenario.high }}"]
    saved = QuestionNumerical.from_dict(q.to_dict())
    assert saved.render({"scenario": {"high": "Maximum"}}).scale_labels == ["None", "Maximum"]
    assert saved.create_response_model()(answer="0").answer == 0


def test_archived_entry_is_a_named_input_without_a_live_visit():
    data = scale("$${q://QID1/ChoiceTextEntryValue}")
    data["SurveyElements"][-1]["Payload"]["Flow"].pop()
    report = import_qsf(data, include_archived_questions=True)
    item = report.archived_questions.survey["read"]
    assert item.parameters == {"scenario"}
    assert item.render({"scenario": {"qsf_QID1_entry": "010.50"}}).scale_labels == ["$010.50", "High"]
    assert "read" not in report.survey.question_names


def test_caption_reaches_model_interview():
    from edsl import Model, Scenario

    rating = QuestionNumerical("rating", "Rate", min_value=0, max_value=10,
                               scale_labels=["Low", ["High ", "{{ scenario.team }}"]])
    result = Survey([rating]).by(Scenario(team="Blue")).by(Model("test", canned_response="3")).run(
        cache=False, disable_remote_inference=True, disable_remote_cache=True,
        progress_bar=False, stop_on_exceptions=True,
    )
    assert "Low | High Blue" in result[0]["prompt"]["rating_user_prompt"].text
