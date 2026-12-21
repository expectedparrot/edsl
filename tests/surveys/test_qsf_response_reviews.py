import pytest

from edsl.coop.exceptions import HumanizeSchemaValidationError
from edsl import Survey
from edsl.coop.coop_humanize_schema import validate_humanize_schema
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_completion_redirects import FINISH, ending, redirect_survey
from tests.surveys.test_qsf_native_randomization import instrument


def confirmation(back="false"):
    data = instrument([["answer_here"]])
    exit = ending("FL_review", FINISH)
    exit["Options"].update(ResponseSummary="Yes", ConfirmResponseSummary="Yes",
                           ConfirmMessageLibrary="lib", ConfirmMessage="review",
                           EOSMessageLibrary="stale", EOSMessage="ignored")
    data["SurveyElements"][-1]["Payload"]["Flow"].append(exit)
    data["SurveyElements"].append({"Element": "SO", "Payload": {"BackButton": back}})
    return data


@pytest.mark.parametrize("back", ["true", "false"])
def test_confirmation_precedes_stop_and_restores_library_text(back):
    data = confirmation(back)
    report = import_qsf(data)
    assert any(d.feature == "ConfirmationMessage" for d in report.diagnostics)
    assert report.flow_endings[0]["confirmation_missing"]
    report = import_qsf(data, completion_messages={"lib": {"review": "Check these answers."}})
    assert not any(d.feature == "ConfirmationMessage" for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    validate_humanize_schema(survey, report.humanize_schema)
    exit, = report.flow_endings
    review = exit["review_question"]
    assert survey.question_names[-2:] == [review, exit["question"]]
    assert survey[review].question_text == "Check these answers."
    settings = report.humanize_schema["survey"]
    assert settings["response_reviews"] == {review: back == "true"}
    assert settings["completion_redirects"]["by_question"][exit["question"]] == FINISH
    assert not settings.get("show_response_summary")
    assert not settings.get("response_summary_on_exit")


def test_selected_receipt_and_unsafe_combinations():
    data = redirect_survey()
    options = data["SurveyElements"][-1]["Payload"]["Flow"][1]["Flow"][0]["Options"]
    options.update(ResponseSummary="Yes", EOSRedirectURL="https://example.org/${e://Field/participant}")
    report = import_qsf(data, allocation_scope="test")
    validate_humanize_schema(report.survey, report.humanize_schema)
    assert report.humanize_schema["survey"]["response_summary_on_exit"] == [report.flow_endings[0]["question"]]
    for conflict in ({"EOSRedirectURL": FINISH}, {"IgnoreResponse": "Yes"},
                     {"ConfirmResponseSummary": "Yes", "ConfirmMessage": "orphan"}):
        original = options.copy()
        options.update(conflict)
        report = import_qsf(data, allocation_scope="test")
        assert any(d.feature == "EndSurvey" and d.source_id == "FL_out" for d in report.diagnostics)
        options.clear()
        options.update(original)


def test_cannot_edit_branch_controllers_or_use_fake_stops():
    report = import_qsf(confirmation("true"))
    survey = report.survey
    name = survey.question_names[0]
    with pytest.raises(HumanizeSchemaValidationError, match="literal end marker"):
        validate_humanize_schema(survey, {"survey": {"response_summary_on_exit": [name]}})
    with pytest.raises(HumanizeSchemaValidationError, match="standalone SurveyMessage"):
        validate_humanize_schema(survey, {"survey": {"response_reviews": {name: True}}})
    survey.add_stop_rule(name, "{{ " + name + ".answer }} == 'exit'")
    with pytest.raises(HumanizeSchemaValidationError, match="independent answers"):
        validate_humanize_schema(survey, report.humanize_schema)
