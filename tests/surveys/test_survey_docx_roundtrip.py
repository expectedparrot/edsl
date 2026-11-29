import pytest

pytest.importorskip("docx")

from docx import Document

from edsl import QuestionFreeText, QuestionLinearScale, QuestionMultipleChoice, Survey
from edsl.instructions import ChangeInstruction, Instruction


def _roundtrip(survey, tmp_path):
    path = tmp_path / "survey.docx"
    survey.to_docx(str(path))
    return Survey.from_docx(str(path)), path


def test_rules_roundtrip_boolean_text_and_scale_comparisons(tmp_path):
    choice = QuestionMultipleChoice(
        question_name="choice", question_text="Choose.", question_options=["No", "Yes"]
    )
    text = QuestionFreeText(question_name="why", question_text="Why?")
    end = QuestionFreeText(question_name="end", question_text="Anything else?")
    survey = Survey([choice, text, end])
    survey.add_skip_rule("why", "{{ choice.answer }} == 'No'")
    survey.add_skip_rule("end", "True")

    imported, _ = _roundtrip(survey, tmp_path)
    rules = imported.rule_collection.non_default_rules
    assert {rule.expression for rule in rules} == {"{{ choice.answer }} == 'No'", "True"}

    free_text = QuestionFreeText(question_name="free_text", question_text="Say a word.")
    followup = QuestionFreeText(question_name="followup", question_text="Continue?")
    survey = Survey([free_text, followup])
    survey.add_skip_rule("followup", "{{ free_text.answer }} == 'exact phrase'")
    imported, _ = _roundtrip(survey, tmp_path)
    assert imported.rule_collection.non_default_rules[0].expression == (
        "{{ free_text.answer }} == 'exact phrase'"
    )

    score = QuestionLinearScale(
        question_name="score", question_text="Score?", question_options=[0, 5, 10]
    )
    survey = Survey([score, QuestionFreeText(question_name="next", question_text="Next?")])
    survey.add_skip_rule("next", "{{ score.answer }} >= 5")
    imported, path = _roundtrip(survey, tmp_path)
    rule = imported.rule_collection.non_default_rules[0]
    assert rule.expression == "{{ score.answer }} >= 5"
    exported = Document(path)
    assert any("Q_score >= 2" in paragraph.text for paragraph in exported.paragraphs)


def test_change_instruction_roundtrips(tmp_path):
    survey = Survey(
        [
            Instruction(name="intro", text="Preface."),
            ChangeInstruction(drop=["intro"]),
            QuestionFreeText(question_name="q0", question_text="Question?"),
        ]
    )
    imported, _ = _roundtrip(survey, tmp_path)
    change = next(
        item for item in imported.recombined_questions_and_instructions()
        if isinstance(item, ChangeInstruction)
    )
    assert change.drop == ["intro"]
    assert imported._instruction_names_to_instructions["intro"].text == "Preface."


def test_dynamic_choice_templates_roundtrip_without_becoming_literals(tmp_path):
    string_options = QuestionMultipleChoice(
        question_name="dynamic_string", question_text="Pick.",
        question_options="{{ dynamic_options }}",
    )
    dict_options = QuestionMultipleChoice(
        question_name="dynamic_dict", question_text="Pick.",
        question_options={"from": "{{ prior.answer }}", "add": ["Other"]},
    )
    imported, _ = _roundtrip(Survey([string_options, dict_options]), tmp_path)
    assert imported.questions[0].question_options == "{{ dynamic_options }}"
    assert imported.questions[1].question_options == {
        "from": "{{ prior.answer }}", "add": ["Other"]
    }


def test_wording_and_negative_scale_labels_roundtrip(tmp_path):
    wording = "Response format: explain.\n1 = strongly disagree; explain.\nSecond paragraph."
    question = QuestionFreeText(question_name="open", question_text=wording)
    scale = QuestionLinearScale(
        question_name="scale", question_text="Scale?", question_options=[-2, -1, 0, 1, 2],
        option_labels={-2: "Low", 2: "High"},
    )
    imported, _ = _roundtrip(Survey([question, scale]), tmp_path)
    assert imported.questions[0].question_text == wording
    assert imported.questions[1].option_labels == {-2: "Low", 2: "High"}


def test_reordered_choice_lines_keep_codes_attached_to_options(tmp_path):
    choice = QuestionMultipleChoice(
        question_name="choice", question_text="Choose.", question_options=["No", "Yes"]
    )
    followup = QuestionFreeText(question_name="followup", question_text="Why?")
    survey = Survey([choice, followup])
    survey.add_skip_rule("followup", "{{ choice.answer }} == 'No'")
    _, path = _roundtrip(survey, tmp_path)

    document = Document(path)
    option_lines = [paragraph for paragraph in document.paragraphs if paragraph.text in {'1 = "No"', '2 = "Yes"'}]
    assert len(option_lines) == 2
    option_lines[0]._p.addprevious(option_lines[1]._p)
    document.save(path)

    imported = Survey.from_docx(str(path))
    assert imported.questions[0].question_options == ["No", "Yes"]
    assert imported.rule_collection.non_default_rules[0].expression == "{{ choice.answer }} == 'No'"


def test_logo_watermark_uses_packaged_asset(tmp_path):
    _, path = _roundtrip(Survey([QuestionFreeText(question_name="q0", question_text="Question?")]), tmp_path)
    assert Document(path).sections[0].header._element.xpath(".//a:blip")


def test_plain_word_file_returns_a_bounded_preview_and_preserves_output(tmp_path):
    import json
    from click.testing import CliRunner
    from edsl.__main__ import app

    path = tmp_path / "plain.docx"
    doc = Document()
    doc.add_heading("Visitor questionnaire", level=1)
    for i in range(22):
        doc.add_paragraph(f"Item {i}. " + "x" * 350)
    doc.add_table(rows=1, cols=1)
    doc.save(path)
    out = tmp_path / "survey.json"
    out.write_text("previous survey")
    for args in (["validate", "--file", str(path)], ["surveys", "import-docx", str(path), "--output", str(out)]):
        response = CliRunner().invoke(app, args)
        assert response.exit_code == 5
        error = json.loads(response.output)["error"]
        assert error["code"] == "VALIDATION_ERROR"
        assert "Heading 2" in error["message"]
        detail, = error["details"]
        assert detail["paragraph_count"] == 23 and detail["table_count"] == 1
        assert detail["preview_truncated"] and len(detail["paragraph_preview"]) == 20
        assert detail["paragraph_preview"][0] == "Visitor questionnaire"
        assert max(map(len, detail["paragraph_preview"])) <= 240
    assert out.read_text() == "previous survey"


def test_empty_export_and_instruction_only_survey_remain_readable(tmp_path):
    empty, _ = _roundtrip(Survey([]), tmp_path)
    assert empty.question_names == []
    survey = Survey([Instruction(name="intro", text="Question type: pick any.")])
    restored, _ = _roundtrip(survey, tmp_path)
    assert restored._instruction_names_to_instructions["intro"].text == "Question type: pick any."


@pytest.mark.parametrize("threshold", ["24*7", "48/2", "1+2", "25-1", "25%2"])
def test_word_numerical_routing_arithmetic_roundtrips(tmp_path, threshold):
    import json
    from click.testing import CliRunner
    from edsl import QuestionNumerical
    from edsl.__main__ import app

    hours = QuestionNumerical(question_name="hours", question_text="How many hours?")
    note = QuestionFreeText(question_name="note", question_text="Why?")
    expression = "{{ hours.answer }} > " + threshold
    survey = Survey([hours, note])
    survey.add_skip_rule("note", expression)
    restored, path = _roundtrip(survey, tmp_path)
    assert [rule.expression for rule in restored.rule_collection.non_default_rules] == [expression]
    result = CliRunner().invoke(app, ["validate", "--file", str(path)])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["status"] == "ok"


def test_word_routing_codes_are_exact_and_numerical_thresholds_still_work(tmp_path):
    import json
    from click.testing import CliRunner
    from edsl import QuestionNumerical
    from edsl.__main__ import app

    mode = QuestionMultipleChoice(question_name="mode", question_text="Travel?", question_options=["Bike", "Bus", "Walk"])
    hours = QuestionNumerical(question_name="hours", question_text="How long?")
    note = QuestionFreeText(question_name="note", question_text="Why?")
    survey = Survey([mode, hours, note])
    survey.add_rule("mode", "{{ mode.answer }} == 'Walk'", "note")
    survey.add_skip_rule("note", "{{ hours.answer }} > 2.5")
    restored, path = _roundtrip(survey, tmp_path)
    assert "{{ hours.answer }} > 2.5" in [r.expression for r in restored.rule_collection.non_default_rules]
    doc = Document(path)
    rule = next(p for p in doc.paragraphs if "IF Q_mode == 3," in p.text)
    rule.text = rule.text.replace("== 3,", "== 3.0,")
    doc.save(path)
    valid = CliRunner().invoke(app, ["validate", "--file", str(path)])
    assert valid.exit_code == 0, valid.output
    assert len(json.loads(valid.output)["data"]["normalized"]["questions"]) == 3
    for token in ("2.5", "3.0000000000000000001", "4"):
        original = rule.text
        rule.text = original.replace("== 3.0,", f"== {token},")
        doc.save(path)
        with pytest.raises(ValueError, match="Q_mode") as exc:
            Survey.from_docx(path)
        assert token in str(exc.value) and "1 through 3" in str(exc.value)
        result = CliRunner().invoke(app, ["validate", "--file", str(path)])
        assert result.exit_code == 5
        details, = json.loads(result.output)["error"]["details"]
        assert details["question_id"] == "Q_mode" and details["invalid_code"] == token
        assert details["response_codes"] == [{"code": i, "label": v} for i, v in enumerate(mode.question_options, 1)]
        rule.text = original


@pytest.mark.parametrize("name", ["one", "two"])
def test_missing_word_question_heading_does_not_merge_records(tmp_path, name):
    survey = Survey([QuestionFreeText(question_name=name, question_text="Explain.") for name in ("one", "two")])
    _, path = _roundtrip(survey, tmp_path)
    doc = Document(path)
    heading = next(p for p in doc.paragraphs if p.text == f"Q_{name} ({name})")
    heading.style = "Normal"
    doc.save(path)
    with pytest.raises(ValueError, match="corresponding Heading 2"):
        Survey.from_docx(path)


def test_malformed_question_heading_and_partial_code_fail_instead_of_dropping_content(tmp_path):
    from edsl.surveys.survey_export import _docx_logic_to_expression

    q = QuestionMultipleChoice(question_name="channel", question_text="Channel?", question_options=["Mail", "Phone"])
    by_id = {"Q_channel": ({"option_codes": {1: "Mail", 2: "Phone"}}, q)}
    assert _docx_logic_to_expression("Q_channel == 1,5", by_id) is None
    assert _docx_logic_to_expression("Q_channel == 1*2", by_id) is None
    _, path = _roundtrip(Survey([q]), tmp_path)
    doc = Document(path)
    heading = next(p for p in doc.paragraphs if p.text.startswith("Q_channel"))
    heading.text = "Q_channel (channel"
    doc.save(path)
    with pytest.raises(ValueError, match="Malformed DOCX question heading"):
        Survey.from_docx(path)
