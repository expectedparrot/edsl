from copy import deepcopy
import pytest

from edsl.interop.qsf import import_qsf, bind_metadata_to_page
from tests.surveys.test_qsf_page_timers import source


def instrument():
    data, block, raw = source()
    raw.update(
        QuestionType="Meta",
        Selector="Browser",
        Configuration={},
        DataExportTag="Device",
        Choices={"4": {"Display": "Screen Resolution"}},
    )
    return data, block, raw


def test_capture_uses_source_page_and_export_name():
    data, _, _ = instrument()
    result = import_qsf(data)
    (receipt,) = result.browser_metadata
    assert receipt["choice_ids"] == {"screen_resolution": "4"}
    (capture,) = result.humanize_schema["survey"]["browser_metadata"]
    assert capture == {
        "page": receipt["capture"]["page"],
        "key": "qsf_QID3",
        "fields": {"screen_resolution": "Device_Resolution"},
    }
    assert result.survey.question_groups[capture["page"]] == (1, 1)
    assert receipt["source_page"] == 2


@pytest.mark.parametrize(
    "cause",
    ["conditional_alone", "script", "repeated", "script_alone", "repeated_alone"],
)
def test_unresolved_metadata_stays_under_review(cause):
    data, block, raw = instrument()
    if cause.endswith("_alone"):
        block["BlockElements"].insert(-1, {"Type": "Page Break"})
    if cause == "conditional_alone":
        raw["DisplayLogic"] = {"unknown": True}
    elif cause.startswith("script"):
        raw["QuestionJS"] = "custom"
    else:
        block["BlockElements"].append(deepcopy(block["BlockElements"][-1]))
    report = import_qsf(data)
    assert all("reason" in r for r in report.browser_metadata)
    assert "browser_metadata" not in report.humanize_schema.get("survey", {})


def test_archived_metadata_is_inactive_until_restored():
    data, block, _ = instrument()
    data["SurveyElements"][2]["Payload"].append(
        dict(ID="BL_trash", Type="Trash", BlockElements=[block["BlockElements"].pop()])
    )
    report = import_qsf(data, include_archived_questions=True)
    assert not report.browser_metadata
    template = report.archived_questions.metadata_templates["QID3"]
    assert bind_metadata_to_page(template, "new_page") == {
        "key": "qsf_QID3",
        "fields": {"screen_resolution": "Device_Resolution"},
        "page": "new_page",
    }


def test_unused_block_keeps_its_metadata_off_the_live_survey():
    from tests.surveys.test_qsf_page_timers import archived_source

    data, _, raw = archived_source()
    _, _, metadata = instrument()
    raw.clear()
    raw.update(metadata)
    report = import_qsf(data, include_archived_questions=True)
    assert not report.browser_metadata
    archived = report.archived_questions.metadata_blocks["BL_1"]
    (receipt,) = archived.browser_metadata
    (capture,) = archived.humanize_schema["survey"]["browser_metadata"]
    assert archived.survey.question_names == ["feedback"]
    assert archived.survey.question_groups[capture["page"]] == (0, 0)
    assert receipt["flow_id"] is None and receipt["source_page"] == 2


def test_inconsistent_field_selection_is_flagged():
    data, _, raw = instrument()
    raw["ChoiceOrder"] = ["2"]
    report = import_qsf(data)
    assert "choices disagree" in report.browser_metadata[0]["reason"]


@pytest.mark.parametrize("separator", ["explicit", "skip"])
def test_isolated_metadata_has_no_capture_or_extra_page(separator):
    from tests.surveys.test_qsf_import import instrument as with_skip

    data, block, _ = instrument()
    elements = block["BlockElements"]
    elements.insert(1, elements.pop())
    if separator == "skip":
        elements[0].update(
            with_skip()["SurveyElements"][2]["Payload"][0]["BlockElements"][0]
        )
    else:
        elements.insert(1, {"Type": "Page Break"})
    report = import_qsf(data)
    (receipt,) = report.browser_metadata
    assert receipt["source_page"] == 2
    assert "capture" not in receipt
    assert "browser_metadata" not in report.humanize_schema.get("survey", {})
    assert report.survey.question_names == ["consent", "feedback"]
    assert sorted(report.survey.question_groups.values()) == [(0, 0), (1, 1)]
    template = receipt["inactive_template"]
    assert template["choice_ids"] == {"screen_resolution": "4"}
    assert template["export_tag"] == "Device"
    assert bind_metadata_to_page(template, "new_page") == {
        "key": "qsf_QID3",
        "page": "new_page",
        "fields": {"screen_resolution": "Device_Resolution"},
    }
    if separator == "skip":
        for selected, expected in (("Non", None), ("Oui", "feedback")):
            session = report.survey.start_session()
            session.answer("consent", selected)
            session.forward()
            assert session.current_name == expected


def test_unmapped_prompt_does_not_make_metadata_inactive():
    data, _, _ = instrument()
    data["SurveyElements"][0]["Payload"]["QuestionType"] = "Unsupported"
    (receipt,) = import_qsf(data).browser_metadata
    assert "unmapped member" in receipt["reason"]
    assert "inactive_template" not in receipt
