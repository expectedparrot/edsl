"""A survey-wide anonymous link applies at entry and every ordinary exit."""

from copy import deepcopy
import json

from click.testing import CliRunner
from pydantic import ValidationError
import pytest

from edsl.__main__ import app
from edsl.coop.coop_humanize_schema import SurveyHumanizeSchema, validate_humanize_schema
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_completion_redirects import redirect_survey
from tests.surveys.test_qsf_discard import screening


def anonymous(data):
    data["SurveyElements"].append({
        "Element": "SO", "Payload": {"AnonymizeResponse": "Yes"},
    })
    return data


def test_anonymous_link_preserves_repeated_stop_and_notice(tmp_path):
    data = redirect_survey()
    screen = data["SurveyElements"][-1]["Payload"]["Flow"][1]["Flow"][0]
    screen["Options"].update(
        AnonymizeResponse="Yes", SurveyTermination="DisplayMessage",
        EOSMessageLibrary="library", EOSMessage="message",
    )
    data = anonymous(data)
    original = deepcopy(data)
    report = import_qsf(data, allocation_scope="study",
                        completion_messages={"library": {"message": "Thank you."}})
    assert data == original
    validate_humanize_schema(report.survey, report.humanize_schema)
    settings = report.humanize_schema["survey"]
    assert settings["anonymous_link_only"] is True
    marker = next(e for e in report.flow_endings if e["flow_id"] == screen["FlowID"])
    assert settings["completion_messages"]["by_question"][marker["question"]] == "Thank you."
    assert "discard_on_exit" not in settings

    src = tmp_path / "study.qsf"
    src.write_text(json.dumps(anonymous(redirect_survey())))
    reply = CliRunner().invoke(app, ["surveys", "import-qsf", str(src),
        "--allocation-scope", "study", "--output", str(tmp_path / "study.ep")])
    assert reply.exit_code == 0, reply.output
    result = json.loads(reply.output)
    assert result["data"]["anonymous_link_only"] is True
    assert "QSF_ANONYMOUS_LINK_ONLY" in {item["code"] for item in result["warnings"]}
    guide = CliRunner().invoke(app, result["data"]["anonymous_link_guide"].split()[1:])
    assert guide.exit_code == 0 and "anonymous_link_only" in guide.output


@pytest.mark.parametrize("switch", ["true", "Yes"])
def test_thank_you_is_inactive_only_for_a_survey_wide_anonymous_link(tmp_path, switch):
    data = redirect_survey()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    early, final = flow[1]["Flow"][0], flow[-1]
    early["Options"].update(EmailThankYou=switch, AnonymizeResponse="Yes")
    final["Options"].update(EmailThankYou=switch, SurveyTermination="DisplayMessage",
                            EOSMessageLibrary="lib", EOSMessage="finish")
    library = {"lib": {"finish": "Thank you for your time."}}
    identified = import_qsf(data, allocation_scope="study", completion_messages=library)
    assert {"FL_out", "FL_complete"} <= {
        d.source_id for d in identified.diagnostics if d.feature == "EndSurvey"
    }
    anonymous(data)
    original = deepcopy(data)
    report = import_qsf(data, allocation_scope="study", completion_messages=library)
    assert data == original
    assert not any(d.feature == "EndSurvey" for d in report.diagnostics)
    first, last = report.flow_endings
    assert first["inactive_thank_you_email"] and last["inactive_thank_you_email"]
    assert first["redirect_url"] == early["Options"]["EOSRedirectURL"]
    settings = report.humanize_schema["survey"]
    assert settings["anonymous_link_only"]
    assert settings["completion_messages"]["by_question"][last["question"]] == library["lib"]["finish"]
    assert not any("email" in key for key in settings)
    validate_humanize_schema(report.survey, report.humanize_schema)

    src = tmp_path / "anonymous.qsf"
    src.write_text(json.dumps(data))
    output = CliRunner().invoke(app, ["surveys", "import-qsf", str(src),
        "--allocation-scope", "study", "--output", str(tmp_path / "study.ep")])
    assert output.exit_code == 0, output.output
    result = json.loads(output.output)
    assert result["data"]["inactive_thank_you_emails"] == ["FL_out", "FL_complete"]
    assert "QSF_INACTIVE_THANK_YOU_EMAIL" in {w["code"] for w in result["warnings"]}
    missing = import_qsf(data, allocation_scope="study")
    assert any(d.feature == "EndSurvey" and d.source_id == "FL_complete" for d in missing.diagnostics)


def test_anonymous_link_keeps_explicit_discard_markers():
    data, _ = screening()
    report = import_qsf(anonymous(data), allocation_scope="study")
    settings = report.humanize_schema["survey"]
    assert settings["anonymous_link_only"] is True
    assert set(settings["discard_on_exit"]) == {
        step["question"] for step in report.flow_endings if step.get("discard_response")
    }
    assert len(settings["discard_on_exit"]) == 2


@pytest.mark.parametrize("change", [{"AnonymizeResponse": "No"}, {"EmailThankYou": "unknown"},
                                    {"IgnoreResponse": "Yes"}])
def test_other_exit_effects_stay_in_review(change):
    data = redirect_survey()
    options = data["SurveyElements"][-1]["Payload"]["Flow"][1]["Flow"][0]["Options"]
    options.update({"AnonymizeResponse": "Yes", **change})
    report = import_qsf(anonymous(data), allocation_scope="study")
    assert any(d.feature == "EndSurvey" for d in report.diagnostics)


@pytest.mark.parametrize("invalid", [{"anonymous_link_only": "false"},
                                     {"anonymous_link_only": True, "login_required": True}])
def test_identity_conflicts_rejected(invalid):
    with pytest.raises(ValidationError):
        SurveyHumanizeSchema(**invalid)
