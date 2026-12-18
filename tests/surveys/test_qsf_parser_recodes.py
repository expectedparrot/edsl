from edsl.surveys.qsf_parser import QSFParser


def test_likert_scale_recodes_and_statement_export_tags_use_separate_ids():
    matrix = {
        "QuestionType": "Matrix",
        "Selector": "Likert",
        "SubSelector": "SingleAnswer",
        "Choices": {"1": {"Display": "Head"}, "3": {"Display": "Chest"}},
        "ChoiceOrder": [3, 1],
        "ChoiceDataExportTags": {"1": "pain_head", "3": "pain_chest"},
        "Answers": {"1": {"Display": "None"}, "18": {"Display": "Some"}},
        "AnswerOrder": [18, 1],
        "RecodeValues": {"1": "0", "18": "2"},
    }
    multiple_choice = {
        "QuestionType": "MC",
        "Selector": "SAVR",
        "Choices": {"3": {"Display": "Yes"}, "4": {"Display": "No"}},
        "ChoiceOrder": [4, 3],
        "RecodeValues": {"3": "1"},
    }
    source = {
        "SurveyEntry": {"SurveyName": "Export codes"},
        "SurveyElements": [
            {"Element": "SQ", "PrimaryAttribute": "QID1", "Payload": matrix},
            {"Element": "SQ", "PrimaryAttribute": "QID2", "Payload": multiple_choice},
            {
                "Element": "BL",
                "Payload": [
                    {
                        "ID": "BL_1",
                        "Type": "Default",
                        "BlockElements": [
                            {"Type": "Question", "QuestionID": "QID1"},
                            {"Type": "Question", "QuestionID": "QID2"},
                        ],
                    }
                ],
            },
            {
                "Element": "FL",
                "Payload": {"Type": "Root", "Flow": [{"Type": "Block", "ID": "BL_1"}]},
            },
        ],
    }
    questions = {q.id: q for q in QSFParser(source).parse().questions}
    parsed = questions["QID1"]
    assert [(c.id, c.export_tag, c.recode) for c in parsed.choices] == [
        ("3", "pain_chest", None),
        ("1", "pain_head", None),
    ]
    assert [(c.id, c.text, c.recode) for c in parsed.scale] == [
        ("18", "Some", "2"),
        ("1", "None", "0"),
    ]
    assert [(c.id, c.recode) for c in questions["QID2"].choices] == [
        ("4", None),
        ("3", "1"),
    ]
