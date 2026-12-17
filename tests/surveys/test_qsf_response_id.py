"""One public result per interview, including repeated messages on different pages."""

import json
import re

import pytest

from edsl import QuestionRandom, Survey
from edsl.interop.qsf import import_qsf
from edsl.questions.exceptions import QuestionAnswerValidationError
from tests.surveys.test_qsf_native_randomization import instrument
from tests.test_cli_qsf import invoke

TOKEN = "${e://Field/ResponseID}"


def source():
    doc = instrument((("first",), ("last",)))
    for element in doc["SurveyElements"][:2]:
        element["Payload"].update(QuestionText=f"Code <b>{TOKEN}</b>", QuestionType="DB", Selector="TB")
    return doc


def test_numeric_draw_format_unchanged_and_code_survives_reload():
    draw = QuestionRandom("coin")
    assert "result_type" not in draw.to_dict()
    assert isinstance(draw.answer_question_directly()["answer"], float)
    with pytest.raises(ValueError):
        QuestionRandom("wrong", result_type="uuid")
    code = QuestionRandom("receipt", result_type="response_id")
    q = Survey.from_dict(Survey([code]).to_dict()).questions[0]
    assert q.result_type == "response_id"
    a, b = q.answer_question_directly(), q._simulate_answer()
    assert re.fullmatch("R_[A-Za-z0-9]{16}", a["answer"]) and a != b
    assert q._validate_answer(a) == a
    for invalid in (0.5, "R_short", "R_" + "/" * 16):
        with pytest.raises(QuestionAnswerValidationError):
            q._validate_answer(dict(answer=invalid))


def test_code_is_drawn_once_and_the_cli_names_the_result_column(tmp_path):
    doc = source()
    report = import_qsf(doc)
    survey = Survey.from_dict(report.survey.to_dict())
    draw, first, last = survey.questions
    assert draw.result_type == "response_id"
    assert first.question_text == last.question_text == "Code {{ " + draw.question_name + ".answer }}"
    assert not any(d.feature == "PipedText" for d in report.diagnostics)
    path = tmp_path / "study.qsf"
    path.write_text(json.dumps(doc))
    result, response = invoke(path, tmp_path / "study.ep")
    assert result.exit_code == 0, result.output
    plan, = response["data"]["response_ids"]
    assert plan["question"] == draw.question_name and plan["external_source_ids"] == []
    assert plan["source_ids"] == ["QIDfirst", "QIDlast"]


@pytest.mark.parametrize("shadow", [
    dict(Type="EmbeddedData", EmbeddedData=[dict(Field="ResponseId", Type="Recipient")]),
    dict(Type="WebService", SchemaVersion=0, ResponseMap=[dict(key="code", value="ResponseID")]),
])
def test_an_explicit_writer_blocks_automatic_codes(shadow):
    doc = source()
    doc["SurveyElements"][-1]["Payload"]["Flow"].insert(0, dict(shadow, FlowID="FL_input"))
    report = import_qsf(doc)
    assert not any(a.get("kind") == "response_id" for a in report.assignments)


def test_unsupported_external_frame_stays_plain_text_and_is_reported():
    doc = source()
    doc["SurveyElements"][0]["Payload"]["QuestionText"] = (
        '<iframe src="https://example.invalid/join/' + TOKEN + '"></iframe>'
    )
    report = import_qsf(doc)
    code, first, _ = report.survey.questions
    assert first.question_text == "[https://example.invalid/join/{{ " + code.question_name + ".answer }}]"
    assert first.question_name not in report.message_prompts
    assert any(d.feature == "ResponseIdLink" for d in report.diagnostics)
    plan, = [a for a in report.assignments if a.get("kind") == "response_id"]
    assert plan["external_source_ids"] == ["QIDfirst"]


def test_inactive_and_attribute_only_tokens_do_not_allocate_a_draw():
    doc = source()
    doc["SurveyElements"][-1]["Payload"]["Flow"].pop()
    doc["SurveyElements"][0]["Payload"]["QuestionText"] = '<span title="' + TOKEN + '">Done</span>'
    assert not any(q.question_type == "random" for q in import_qsf(doc).survey.questions)
