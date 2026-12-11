from copy import deepcopy

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_import import instrument


def source():
    data = instrument()
    block = data["SurveyElements"][2]["Payload"][0]
    block["BlockElements"][0].pop("SkipLogic")
    block["BlockElements"].append({"Type": "Question", "QuestionID": "QID3"})
    raw = {
        "QuestionID": "QID3",
        "DataExportTag": "ReadTime",
        "QuestionType": "Timing",
        "Selector": "PageTimer",
        "QuestionText": "Timing",
        "Choices": {"3": {"Display": "Page Submit"}, "4": {"Display": "Click Count"}},
        "Configuration": {"MinSeconds": "2", "MaxSeconds": "10.5", "ShowTimer": True},
    }
    data["SurveyElements"].append(
        {"Element": "SQ", "PrimaryAttribute": "QID3", "Payload": raw}
    )
    return data, block, raw


def test_timer_uses_reloaded_page_group_and_preserves_source_controls():
    data, block, _ = source()
    block["BlockElements"][-1]["SkipLogic"] = [
        {
            "Condition": "LessThan",
            "ChoiceLocator": "q://QID3/ChoiceNumericEntryValue/3",
            "Value": "9",
            "SkipToDestination": "ENDOFSURVEY",
        }
    ]
    result = import_qsf(data)
    survey = Survey.from_dict(result.survey.to_dict())
    assert survey.question_names == ["consent", "feedback"]
    schema = result.humanize_schema["survey"]
    assert schema["presentation"] == "group"
    (timer,) = schema["page_timers"]
    assert survey.question_groups[timer["page"]["group"]] == (1, 1)
    assert timer["source"] == {
        "qid": "QID3",
        "export_tag": "ReadTime",
        "choice_ids": {"page_submit": "3", "click_count": "4"},
    }
    assert (
        timer["min_seconds"],
        timer["auto_advance_seconds"],
        timer["end_if_submit_before_seconds"],
        timer["show_timer"],
    ) == (2, 10.5, 9, True)
    (record,) = result.page_timers
    assert (record["source_page"], record["block_id"], record["flow_id"]) == (
        2,
        "BL_1",
        "FL_2",
    )
    assert result.skips[0]["status"] == "humanize"


@pytest.mark.parametrize(
    "case,reason",
    [
        ("shared", "Multiple timers"),
        ("empty", "empty"),
        ("seconds", "Seconds"),
        ("bad_cutoff", "skip predicate"),
        ("minmax", "precedes"),
        ("conditional", "custom behavior"),
    ],
)
def test_unresolved_timer_retains_source_location_and_withholds_companion(case, reason):
    data, block, raw = source()
    elements = block["BlockElements"]
    if case == "shared":
        elements.append(deepcopy(elements[-1]))
    elif case == "empty":
        elements.insert(-1, {"Type": "Page Break"})
    elif case == "seconds":
        raw["Configuration"]["Seconds"] = 3
    elif case == "bad_cutoff":
        elements[-1]["SkipLogic"] = [
            {"Condition": "GreaterThan", "SkipToDestination": "ENDOFSURVEY"}
        ]
    elif case == "minmax":
        raw["Configuration"]["MinSeconds"] = 12
    else:
        raw["QuestionJS"] = "source script"
    report = import_qsf(data)
    assert report.humanize_schema is None
    assert all(reason in r["reason"] and r["qid"] == "QID3" for r in report.page_timers)


def test_unused_definition_does_not_impose_a_timer():
    data, block, _ = source()
    block["BlockElements"].pop()
    report = import_qsf(data)
    assert not report.page_timers
    assert report.humanize_schema == {"questions": {}}
