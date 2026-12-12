from copy import deepcopy

import pytest

from edsl import QuestionImageClick, Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_page_timers import source


def instrument():
    data, block, timer = source()
    raw = {
        "QuestionID": "QID4",
        "DataExportTag": "Location",
        "QuestionType": "HeatMap",
        "Selector": "Image",
        "QuestionText": "Select a place on the map.",
        "Width": 40,
        "Height": 50,
        "Clicks": 1,
        "GraphicID": "IM_map",
        "Choices": {"1": {"Display": "X,Y"}},
        "Validation": {"Settings": {"Type": "None", "ForceResponse": "OFF"}},
        "Regions": [
            {
                "Description": "City",
                "Type": "Polygon",
                "Shapes": [[{"X": 0, "Y": 0}, {"X": 20, "Y": 0}, {"X": 0, "Y": 20}]],
            }
        ],
    }
    block["BlockElements"].insert(-1, {"Type": "Question", "QuestionID": "QID4"})
    data["SurveyElements"].append(
        {"Element": "SQ", "PrimaryAttribute": "QID4", "Payload": raw}
    )
    return data, raw


@pytest.mark.parametrize("forced", ["ON", "OFF"])
def test_maps_image_slots_and_region_without_activating_disabled_validation(forced):
    data, raw = instrument()
    raw["Validation"]["Settings"].update(
        ForceResponse=forced, CustomValidation={"Logic": "disabled"}
    )
    files = {"IM_map": QuestionImageClick.example().stimulus_file()}
    report = import_qsf(data, graphics=files)
    (name,) = next(r["edsl_names"] for r in report.questions if r["qid"] == "QID4")
    reloaded = Survey.from_dict(report.survey.to_dict())[name]
    assert reloaded.question_type == "image_click"
    assert (
        reloaded.image_width,
        reloaded.image_height,
        reloaded.min_clicks,
        reloaded.max_clicks,
    ) == (40, 50, int(forced == "ON"), 1)
    assert reloaded.stimulus_file().base64_string == files["IM_map"].base64_string
    assert reloaded.region_hits([{"x": 5.25, "y": 4}]) == [True]
    assert reloaded.region_hits([{"x": 38, "y": 43}]) == [False]
    assert Survey.from_qsf(data, graphics=files)[name] == reloaded


@pytest.mark.parametrize(
    "cause", ["missing_asset", "script", "custom_validation", "slot_count", "shape"]
)
def test_unresolved_behavior_stays_under_review(cause):
    data, raw = instrument()
    files = {"IM_map": QuestionImageClick.example().stimulus_file()}
    if cause == "missing_asset":
        files.clear()
    elif cause == "script":
        raw["QuestionJS"] = "customSurveyScript()"
    elif cause == "custom_validation":
        raw["Validation"]["Settings"]["Type"] = "CustomValidation"
    elif cause == "slot_count":
        raw["Clicks"] = 2
    else:
        raw["Regions"][0]["Type"] = "Unrecognized"
    report = import_qsf(data, graphics=files)
    assert not next(r["edsl_names"] for r in report.questions if r["qid"] == "QID4")
    assert any(
        d.source_id == "QID4" and d.feature == "HeatMap" for d in report.diagnostics
    )


def test_archive_keeps_image_outside_live_survey():
    data, raw = instrument()
    block = data["SurveyElements"][2]["Payload"][0]
    archived = next(e for e in block["BlockElements"] if e.get("QuestionID") == "QID4")
    block["BlockElements"].remove(archived)
    data["SurveyElements"][2]["Payload"].append(
        {"ID": "BL_trash", "Type": "Trash", "BlockElements": [deepcopy(archived)]}
    )
    report = import_qsf(
        data,
        graphics={"IM_map": QuestionImageClick.example().stimulus_file()},
        include_archived_questions=True,
    )
    archive = report.archived_questions
    (name,) = next(r["edsl_names"] for r in archive.questions if r["qid"] == "QID4")
    assert name not in report.survey.question_names
    assert Survey.from_dict(archive.survey.to_dict())[name].region_hits([]) == [False]
