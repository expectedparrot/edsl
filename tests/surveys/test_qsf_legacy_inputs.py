import pytest

from edsl.surveys.qsf_parser import QSFParser


def parse_question(payload):
    data = {
        "SurveyEntry": {},
        "SurveyElements": [
            {"Element": "SQ", "PrimaryAttribute": "QID7", "Payload": payload},
            {"Element": "FL", "Payload": {"Type": "Root", "Flow": []}},
        ],
    }
    return QSFParser(data).parse().questions[0]


def test_array_choice_ids_join_to_source_recodes_and_tags_after_reordering():
    choices = [{"Display": "Zero"}, {"Display": "One", "TextEntry": "true"}]
    question = parse_question(
        {
            "Choices": choices,
            "ChoiceOrder": [1, "0"],
            "RecodeValues": [0, 10],
            "ChoiceDataExportTags": ["zero_tag", "one_tag"],
            "Answers": [{"Display": "Low"}, {"Display": "High"}],
        }
    )
    assert [
        (c.id, c.text, c.order, c.recode, c.export_tag) for c in question.choices
    ] == [
        ("1", "One", 0, "10", "one_tag"),
        ("0", "Zero", 1, "0", "zero_tag"),
    ]
    assert [(c.id, c.text) for c in question.scale] == [("0", "Low"), ("1", "High")]
    assert question.metadata["qsf_choices"] == choices


def test_unresolved_array_reference_names_the_question_and_axis():
    with pytest.raises(
        ValueError, match="QID7 Answers: source array has no choice at index 2"
    ):
        parse_question({"Answers": [{"Display": "Only"}], "AnswerOrder": [2]})


def test_validation_sentinel_and_named_legacy_constraint():
    q = parse_question({"Validation": "None"})
    assert q.validation is None and q.metadata["qsf_validation"] == "None"
    q = parse_question({"Validation": "CustomValidation"})
    assert q.validation.type == q.validation.raw == "CustomValidation"
    assert q.validation.force_response is None
    q = parse_question({"Validation": {"Settings": {"ForceResponse": "ON"}}})
    assert q.validation.force_response is True


def test_null_entries_preserve_surrounding_block_and_flow():
    block = {
        "ID": "BL_a",
        "BlockElements": [
            {"Type": "Question", "QuestionID": "QID1"},
            None,
            {"Type": "Question", "QuestionID": "QID2"},
        ],
    }
    child = {"Type": "Standard", "ID": "BL_a", "FlowID": "FL_2", "Flow": None}
    qsf = {
        "SurveyEntry": {},
        "SurveyElements": [
            {"Element": "BL", "Payload": [block]},
            {"Element": "FL", "Payload": {"Type": "Root", "Flow": [child]}},
        ],
    }
    parsed = QSFParser(qsf).parse()
    assert [e.question_id for e in parsed.blocks[0].elements] == ["QID1", "QID2"]
    assert parsed.blocks[0].raw == block
    assert parsed.flow.children[0].block_id == "BL_a"
    assert parsed.flow.children[0].children == []
