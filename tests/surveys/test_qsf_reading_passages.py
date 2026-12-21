import pytest

from edsl.coop.coop_humanize_schema import PromptElement
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_import import choice_free_passage
from tests.surveys.test_qsf_side_by_side import picture_table


def test_reading_preserves_links_and_ordered_pictures(tmp_path):
    data, raw = choice_free_passage()
    _, _, files = picture_table(tmp_path)
    raw["QuestionText"] = (
        '<p style="margin:0px"><a href="https://example.org/item?a=1&amp;b=2" target="_blank">'
        '<em>Study details</em></a></p><br>'
        '<img src="https://example.qualtrics.com/CP/Graphic.php?IM=IM_left" alt="A" width="120">'
        '<a href="mailto:team@example.org?subject=Study%20question">Contact us</a>'
        '<img src="https://example.qualtrics.com/CP/Graphic.php?IM=IM_right">'
    )
    raw["QuestionText_Unsafe"] = raw["QuestionText"]
    report = import_qsf(data, graphics=files)
    item = report.survey["consent"]
    assert item.question_type == "survey_message"
    nodes = report.humanize_schema["questions"]["consent"]["prompt_content"]
    paragraph, br, left, mail, right = [PromptElement.model_validate(node) for node in nodes]
    link, = paragraph.children
    assert link.href == "https://example.org/item?a=1&b=2"
    assert link.children[0].children == ["Study details"]
    assert br.tag == "br" and left.width == 120 and left.alt == "A"
    assert mail.href == "mailto:team@example.org?subject=Study%20question"
    assert link.href in item.question_text and mail.href in item.question_text
    assert item.question_text.index(left.field) < item.question_text.index(right.field)
    assert report.scenario_list[0][left.field].base64_string == files["IM_left", ""].base64_string
    missing = import_qsf(data, graphics={("IM_left", ""): files["IM_left", ""]})
    assert not missing.questions[0]["edsl_names"]
    assert missing.scenario_list is None


@pytest.mark.parametrize("tag", [
    '<a href="javascript:void(0)">Go</a>', '<a href="//example.org">Go</a>',
    '<a href="https://example.org" onclick="alert(1)">Go</a>',
    '<a href="https://example.org" target="_self">Go</a>',
    '<a href="https://example.org"><a href="https://example.com">Go</a></a>',
    '<a href="https://example.org"> </a>',
    '<a href="mailto:team@example.org?subject=x%0D%0Ato">Go</a>',
    '<a href="https://example.org/{{ answer }}">Go</a>',
    '<a href="https://example.org">Go',
])
def test_unsupported_passage_links_require_review(tag):
    data, raw = choice_free_passage()
    raw["QuestionText"] = "Study " + tag
    assert not import_qsf(data).questions[0]["edsl_names"]


def test_link_does_not_override_response_or_legacy_settings():
    data, raw = choice_free_passage()
    raw["QuestionText"] = '<a href="https://example.org">Go</a>'
    raw["Validation"]["Settings"]["ForceResponse"] = "ON"
    assert not import_qsf(data).questions[0]["edsl_names"]
    raw["Validation"]["Settings"]["ForceResponse"] = "OFF"
    raw["QuestionText_Unsafe"] = "<script>build()</script>"
    assert not import_qsf(data).questions[0]["edsl_names"]
