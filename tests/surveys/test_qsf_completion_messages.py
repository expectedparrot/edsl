from copy import deepcopy
import json

import pytest

from edsl import Survey
from edsl.coop.coop_humanize_schema import validate_humanize_schema
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_completion_redirects import FINISH, SCREEN, redirect_survey

MESSAGE_ID = "MS_shared"
LIBRARY = {
    "UR_out": {MESSAGE_ID: "Your session ended here.\nYou may close this page."},
    "GR_study": {MESSAGE_ID: "Study completed. Thank you!"},
}


def source():
    data = redirect_survey()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    early = flow[1]["Flow"][0]
    early["Options"].update(SurveyTermination="DisplayMessage", EOSMessageLibrary="UR_out", EOSMessage=MESSAGE_ID)
    flow.pop()
    data["SurveyElements"].append({"Element": "SO", "Payload": {
        "SurveyTermination": "DisplayMessage", "EOSMessageLibrary": "GR_study", "EOSMessage": MESSAGE_ID,
    }})
    return data


def test_scoped_messages_survive_saved_survey_and_companion(tmp_path):
    data = source()
    original = deepcopy(data)
    report = import_qsf(data, allocation_scope="study", completion_messages=LIBRARY)
    (early,) = report.flow_endings
    assert early["skip_if"] and not any(d.feature in ("EndSurvey", "SurveyCompletion") for d in report.diagnostics)
    path = tmp_path / "study.ep"
    report.survey.git.save(path)
    saved = Survey.git.load(path, sync_coop=False)
    schema = json.loads(json.dumps(report.humanize_schema))
    validate_humanize_schema(saved, schema)
    assert schema["survey"]["completion_messages"] == {
        "default_text": LIBRARY["GR_study"][MESSAGE_ID],
        "by_question": {early["question"]: LIBRARY["UR_out"][MESSAGE_ID]},
    }
    assert SCREEN not in str(schema)
    assert original == data


@pytest.mark.parametrize("mode", ["DefaultMessage", "Redirect", "DisplayMessage"])
def test_explicit_end_does_not_leak_global_message(mode):
    data = source()
    early = data["SurveyElements"][-2]["Payload"]["Flow"][1]["Flow"][0]
    early["Options"].update(SurveyTermination=mode, EOSMessageLibrary="other", EOSRedirectURL=FINISH)
    report = import_qsf(data, allocation_scope="study", completion_messages=LIBRARY)
    name = report.flow_endings[0]["question"]
    assert report.humanize_schema["survey"]["completion_messages"]["by_question"] == {name: None}
    assert any(d.feature == "EndSurvey" for d in report.diagnostics) == (mode == "DisplayMessage")


def test_natural_tail_keeps_local_message_and_omits_unreachable_global_text():
    data = source()
    flow = data["SurveyElements"][-2]["Payload"]["Flow"]
    local = flow.pop(1)["Flow"][0]
    flow.append(local)
    report = import_qsf(data, allocation_scope="study", completion_messages=LIBRARY)
    (marker,) = report.flow_endings
    assert report.humanize_schema["survey"]["completion_messages"] == {
        "default_text": None, "by_question": {marker["question"]: LIBRARY["UR_out"][MESSAGE_ID]}
    }


@pytest.mark.parametrize("text", ["", "<p>Thanks</p>", "Your code: ${e://Field/code}"])
def test_invalid_library_inputs_do_not_claim_an_exact_message(text):
    with pytest.raises(ValueError, match="text"):
        import_qsf(source(), completion_messages={"UR_out": {MESSAGE_ID: text}})


@pytest.mark.parametrize("flag", [None, "Screened"])
def test_missing_exit_mode_preserves_screen_and_withholds_survey_library_text(flag):
    data = source()
    early = data["SurveyElements"][-2]["Payload"]["Flow"][1]["Flow"][0]
    early["Options"] = {"Advanced": "true", "CountQuotas": "No"}
    if flag:
        early["Options"]["ResponseFlag"] = flag
    for library in (None, LIBRARY):
        report = import_qsf(data, allocation_scope="study", completion_messages=library)
        step, = report.flow_endings
        assert step["review_message"] and step.get("response_flag") == flag
        assert step["skip_if"]
        assert any(d.source_id == step["flow_id"] and d.feature == (
            "CompletionOverride" if library else "EndSurvey"
        ) for d in report.diagnostics)
        if library:
            assert report.humanize_schema["survey"]["completion_messages"] == {
                "default_text": LIBRARY["GR_study"][MESSAGE_ID],
                "by_question": {step["question"]: None},
            }
            validate_humanize_schema(Survey.from_dict(report.survey.to_dict()), report.humanize_schema)

def test_disabled_summary_ignores_confirmation_but_keeps_selected_exit():
    data = source()
    early = data["SurveyElements"][-2]["Payload"]["Flow"][1]["Flow"][0]
    early["Options"].update(ResponseSummary="", ConfirmResponseSummary="Yes",
                            ConfirmMessageLibrary="GR_study", ConfirmMessage=MESSAGE_ID)
    original = deepcopy(data)
    report = import_qsf(data, allocation_scope="study", completion_messages=LIBRARY)
    step, = report.flow_endings
    assert step["completion_text"] == LIBRARY["UR_out"][MESSAGE_ID]
    assert "review_question" not in step and not step.get("response_summary")
    assert data == original
    for state in ("Yes", None):
        early["Options"]["ResponseSummary"] = state
        other = import_qsf(data, allocation_scope="study", completion_messages=LIBRARY)
        assert any(d.feature == "EndSurvey" for d in other.diagnostics)


def test_inherited_exit_ignores_disabled_custom_message():
    data = source()
    early = data["SurveyElements"][-2]["Payload"]["Flow"][1]["Flow"][0]
    early["EndingType"] = "Default"
    early["Options"].update(Advanced="", ResponseSummary="")
    result = import_qsf(data, allocation_scope="study", completion_messages=LIBRARY)
    step, = result.flow_endings
    assert step["skip_if"] and "completion_text" not in step
    assert not any(d.feature == "EndSurvey" for d in result.diagnostics)
    assert result.humanize_schema["survey"]["completion_messages"]["default_text"] == LIBRARY["GR_study"][MESSAGE_ID]
    early["Options"]["EmailThankYou"] = "true"
    assert any(d.feature == "EndSurvey" for d in import_qsf(data).diagnostics)


def test_restore_exit_without_library_ids_only_at_exact_source():
    data = source()
    data["SurveyEntry"]["SurveyID"] = "SV_study"
    flow = data["SurveyElements"][-2]["Payload"]["Flow"]
    early = flow[1]["Flow"][0]
    early["Options"] = {"Advanced": "true", "SurveyTermination": "DisplayMessage"}
    scope = "@flow:SV_study"
    library = {**LIBRARY, scope: {"FL_out": "Screened out."}}
    complete = import_qsf(data, allocation_scope="study", completion_messages=library)
    step, = complete.flow_endings
    assert step["completion_scope"] == scope
    assert complete.humanize_schema["survey"]["completion_messages"] == {
        "default_text": LIBRARY["GR_study"][MESSAGE_ID],
        "by_question": {step["question"]: "Screened out."},
    }
    validate_humanize_schema(complete.survey, complete.humanize_schema)
    for change in ("survey", "flow", "partial", "both", "duplicate"):
        altered = deepcopy(data)
        path = altered["SurveyElements"][-2]["Payload"]["Flow"]
        node = path[1]["Flow"][0]
        if change == "survey":
            altered["SurveyEntry"]["SurveyID"] = "SV_other"
        elif change == "flow":
            node["FlowID"] = "FL_other"
        elif change == "duplicate":
            path[-1]["FlowID"] = node["FlowID"]
        else:
            node["Options"]["EOSMessageLibrary"] = "UR_missing"
            if change == "both":
                node["Options"]["EOSMessage"] = "MS_missing"
        report = import_qsf(altered, allocation_scope="study", completion_messages=library)
        assert any(d.feature == "EndSurvey" for d in report.diagnostics), change
        assert "Screened out." not in str(report.humanize_schema)


def test_terminal_exit_prompt_is_discoverable_before_message_is_supplied():
    data = redirect_survey()
    data["SurveyEntry"]["SurveyID"] = "SV_study"
    exit = data["SurveyElements"][-1]["Payload"]["Flow"][-1]
    exit["Options"] = {"Advanced": "true", "SurveyTermination": "DisplayMessage"}
    draft = import_qsf(data, allocation_scope="study")
    marker = draft.flow_endings[-1]
    assert marker["flow_id"] == "FL_complete" and marker["completion_scope"] == "@flow:SV_study"
    assert not marker.get("completion_text")
    assert any(d.feature == "EndSurvey" and d.source_id == "FL_complete" for d in draft.diagnostics)
