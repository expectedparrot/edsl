from copy import deepcopy

import pytest

from edsl import FileStore, Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument, shuffle


def prompts(original, copy="Again: ${q://QIDsource/QuestionText}"):
    data = instrument([["copy"], ["source"]])
    for item, text in zip(data["SurveyElements"], (copy, original)):
        item["Payload"].update(QuestionType="DB", Selector="TB", QuestionText=text)
    shuffle(data)
    return data


def test_question_text_is_a_definition_even_before_first_exposure():
    data = prompts('<span style="font-size: 18px;">Left &amp; right</span>')
    original = deepcopy(data)
    report = import_qsf(data)
    assert data == original
    assert not any(d.feature in {"Randomizer", "PipedText"} for d in report.diagnostics)
    saved = Survey.from_dict(report.survey.to_dict())
    assert saved["copy"].question_text == "Again: Left & right"
    assert "font-size: 18px" in report.message_css["copy"]
    assert "prompt_content" in report.humanize_schema["questions"]["copy"]
    assert {tuple(saved.draw_question_plan(order_seed=i)["order"]) for i in range(20)} == {
        ("copy", "source"), ("source", "copy"),
    }


def test_prompt_raster_reused_in_shuffled_copy(tmp_path):
    from PIL import Image

    path = tmp_path / "picture.png"
    Image.new("RGB", (4, 3), "green").save(path)
    data = prompts('Before<img src="https://library.qualtrics.com/CP/Graphic.php?IM=IM_pic">After')
    assert any(d.feature == "PipedText" for d in import_qsf(data).diagnostics)
    image = FileStore(str(path))
    report = import_qsf(data, graphics={"IM_pic": image})
    saved = Survey.from_dict(report.survey.to_dict())
    assert not any(d.feature in {"Randomizer", "PipedText"} for d in report.diagnostics)
    field, = report.scenario_list[0].keys()
    assert report.scenario_list[0][field].base64_string == image.base64_string
    for name in ("source", "copy"):
        assert saved[name].question_text.endswith("Before\n![]({{ scenario." + field + " }})\nAfter")


@pytest.mark.parametrize("source", [
    "${q://QIDcopy/QuestionText}", "${q://QIDsource/ChoiceTextEntryValue}",
    "${e://Field/topic}", "&#123;&#123; hidden }}", '<script>update()</script>',
])
def test_dynamic_or_recursive_source_keeps_the_reference_for_review(source):
    report = import_qsf(prompts(source))
    assert any(d.source_id == "QIDcopy" and d.feature == "PipedText" for d in report.diagnostics)


@pytest.mark.parametrize("copy", [
    '<span title="${q://QIDsource/QuestionText}">Title</span>',
    "${q://QIDmissing/QuestionText}",
    "${q://QIDsource/QuestionText/1}",
    "{${q://QIDsource/QuestionText} stuff }}",
])
def test_question_text_never_becomes_template_code_or_an_attribute(copy):
    report = import_qsf(prompts("{", copy))
    assert any(d.source_id == "QIDcopy" and d.feature == "PipedText" for d in report.diagnostics)
