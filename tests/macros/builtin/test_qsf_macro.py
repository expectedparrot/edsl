"""
Test script for the QSF to Survey converter macro.

This script creates a sample QSF file and tests the macro conversion functionality.
"""

import json
import pytest

# Import the macro
from edsl import Survey
from edsl.macros.builtin.qsf_to_survey import qsf_to_survey_macro


def create_sample_qsf():
    """Create a sample QSF file for testing based on the example in qsf_example.py"""
    sample_qsf = {
        "SurveyEntry": {
            "SurveyID": "SV_example123",
            "SurveyName": "Customer Feedback Survey",
            "SurveyDescription": "A sample customer feedback survey for testing QSF macro",
            "SurveyLanguage": "EN",
        },
        "SurveyElements": [
            # Single choice question
            {
                "Element": "SQ",
                "PrimaryAttribute": "QID1",
                "Payload": {
                    "QuestionID": "QID1",
                    "QuestionType": "MC",
                    "Selector": "SAVR",
                    "DataExportTag": "satisfaction",
                    "QuestionText": "How satisfied are you with our service?",
                    "Choices": {
                        "1": {"Display": "Very Dissatisfied"},
                        "2": {"Display": "Dissatisfied"},
                        "3": {"Display": "Neutral"},
                        "4": {"Display": "Satisfied"},
                        "5": {"Display": "Very Satisfied"},
                    },
                    "ChoiceOrder": ["1", "2", "3", "4", "5"],
                },
            },
            # Text input question
            {
                "Element": "SQ",
                "PrimaryAttribute": "QID2",
                "Payload": {
                    "QuestionID": "QID2",
                    "QuestionType": "TE",
                    "Selector": "SL",
                    "DataExportTag": "feedback",
                    "QuestionText": "Please tell us what we could improve:",
                },
            },
            # Block definition
            {
                "Element": "BL",
                "Payload": [
                    {
                        "ID": "BL_main",
                        "Type": "Standard",
                        "Description": "Customer Feedback Questions",
                        "BlockElements": [
                            {"Type": "Question", "QuestionID": "QID1"},
                            {"Type": "Question", "QuestionID": "QID2"},
                        ],
                    }
                ],
            },
            # Flow definition
            {
                "Element": "FL",
                "Payload": {
                    "Type": "Root",
                    "Flow": [{"Type": "Block", "ID": "BL_main"}],
                },
            },
        ],
    }
    return sample_qsf


def test_macro_imports_native_survey_in_block_order(tmp_path):
    qsf = create_sample_qsf()
    block = next(e["Payload"][0] for e in qsf["SurveyElements"] if e["Element"] == "BL")
    block["BlockElements"].reverse()
    path = tmp_path / "instrument.qsf"
    path.write_text(json.dumps(qsf), encoding="utf-8")
    result = qsf_to_survey_macro.output({"qsf_file": str(path)})
    assert result.survey.question_names == ["feedback", "satisfaction"]
    assert result.survey.to_dict() == Survey.from_qsf(path).to_dict()


def test_macro_error_handling(tmp_path):
    path = tmp_path / "missing.qsf"
    with pytest.raises(RuntimeError, match="missing.qsf"):
        qsf_to_survey_macro.output({"qsf_file": str(path)}).survey
