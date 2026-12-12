import pytest

from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_import import choice_free_passage


def survey_source():
    data, raw = choice_free_passage()
    raw.update(
        QuestionType="PGR",
        Selector="DragAndDrop",
        SubSelector="Columns",
        Groups=["A", "B"],
        NumberOfGroups="2",
        Choices={
            "7": {"Display": "Red"},
            "2": {"Display": "Blue"},
            "9": {"Display": "Green"},
        },
        ChoiceOrder=[9, 7, 2],
        Configuration={"Stack": False, "StackItemsInGroups": False},
        Randomization={"Type": "All", "TotalRandSubset": "", "Advanced": None},
        Validation={
            "Settings": {
                "Type": "GroupChoiceRange",
                "ForceResponse": "ON",
                "MinChoices": "1",
                "MaxChoices": "1",
            }
        },
    )
    return data, raw


def test_qsf_preserves_group_order_choice_ids_and_validation():
    data, _ = survey_source()
    report = import_qsf(data)
    q = report.survey["consent"]
    assert q.question_options == ["Green", "Red", "Blue"] and q.group_labels == [
        "A",
        "B",
    ]
    assert q.min_items == 1 and q.min_per_group == q.max_per_group == 1
    assert q.question_name in report.survey.questions_to_randomize
    assert report.humanize_schema["questions"]["consent"]["columns"] == 2
    assert report.humanize_schema["questions"]["consent"]["optional"] is False
    g, r = report.group_ranks["consent"].encode({"B": ["Green"], "A": ["Blue"]})
    assert g == {"9": "1", "7": "", "2": "0"} and r == {"9": "1", "7": "", "2": "1"}


@pytest.mark.parametrize(
    "changes",
    [
        {"Configuration": {"StackItemsInGroups": True}},
        {"QuestionJS": "customQuestion();"},
        {"ChoiceOrder": [2, 7, 7]},
        {"Validation": {"Settings": {"Type": "CustomValidation"}}},
        {"Groups": ["A", "A"]},
        {"Randomization": {"Type": "SubSet", "TotalRandSubset": 1}},
        {"Validation": {"Settings": {"ForceResponse": "ON", "Type": "None"}}},
    ],
)
def test_unresolved_group_rank_features_retain_source_finding(changes):
    data, raw = survey_source()
    raw.update(changes)
    report = import_qsf(data)
    assert "consent" not in report.survey.question_names
    assert any(d.source_id == "QID1" and d.feature == "PGR" for d in report.diagnostics)
