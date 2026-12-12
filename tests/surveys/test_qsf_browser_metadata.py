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


@pytest.mark.parametrize("cause", ["alone", "script", "repeated"])
def test_unresolved_metadata_stays_under_review(cause):
    data, block, raw = instrument()
    if cause == "alone":
        block["BlockElements"].insert(-1, {"Type": "Page Break"})
    elif cause == "script":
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
    receipt, = archived.browser_metadata
    capture, = archived.humanize_schema["survey"]["browser_metadata"]
    assert archived.survey.question_names == ["feedback"]
    assert archived.survey.question_groups[capture["page"]] == (0, 0)
    assert receipt["flow_id"] is None and receipt["source_page"] == 2


def test_inconsistent_field_selection_is_flagged():
    data, _, raw = instrument()
    raw["ChoiceOrder"] = ["2"]
    report = import_qsf(data)
    assert "choices disagree" in report.browser_metadata[0]["reason"]
