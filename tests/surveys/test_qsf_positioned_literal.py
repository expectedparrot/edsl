import pytest

from edsl import Model, Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument


def source():
    data = instrument(groups=(("intro",), ("followup",)))
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    field = {
        "Type": "EmbeddedData",
        "FlowID": "FL_write",
        "EmbeddedData": [
            {"Field": "site", "Type": "Custom", "Value": "007"},
            {"Field": "external", "Type": "Recipient"},
        ],
    }
    flow.insert(1, field)
    for question in data["SurveyElements"][:2]:
        question["Payload"]["QuestionText"] = "Site ${e://Field/site}"
    return data, field, flow


def test_saved_write_becomes_available_only_after_its_page(tmp_path):
    data, _, _ = source()
    report = import_qsf(data)
    assert report.scenario_list is None
    assert any(
        d.source_id == "FL_write" and "recipient" in d.message
        for d in report.diagnostics
    )
    (write,) = report.assignments
    name = write["fields"]["site"]
    path = str(tmp_path / "placed.ep")
    report.survey.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    assert survey.question_names == ["intro", name, "followup"]
    assert "${e://Field/site}" in survey.questions[0].question_text
    (result,) = survey.by(Model("test", canned_response="ok")).run(
        cache=False,
        disable_remote_inference=True,
        disable_remote_cache=True,
        progress_bar=False,
        stop_on_exceptions=True,
    )
    assert result.answer[name] == "007"
    assert "Site 007" in result["prompt"]["followup_user_prompt"].text


@pytest.mark.parametrize(
    "case",
    [
        "guard",
        "dynamic",
        "script",
        "second_writer",
        "field_option",
        "node_option",
        "service",
    ],
)
def test_uncertain_positioned_writes_remain_under_review(case):
    data, field, flow = source()
    if case == "guard":
        flow[1] = {"Type": "Branch", "FlowID": "FL_guard", "Flow": [field]}
    elif case == "dynamic":
        field["EmbeddedData"][0]["Value"] = "${q://QID1}"
    elif case == "service":
        flow.insert(2, {"Type": "WebService", "FlowID": "FL_service"})
    elif case == "script":
        data["SurveyElements"][0]["Payload"][
            "QuestionJS"
        ] = "Qualtrics.SurveyEngine.setEmbeddedData('site','123');"
    elif case == "second_writer":
        flow.append(dict(field, FlowID="FL_other"))
    elif case == "field_option":
        field["EmbeddedData"][0]["Operation"] = "Increment"
    else:
        field["Action"] = "other"
    report = import_qsf(data)
    assert not report.assignments and report.scenario_list is None
    assert any(
        d.source_id == "FL_write" and "translation" in d.message
        for d in report.diagnostics
    )
