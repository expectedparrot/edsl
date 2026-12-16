"""Summary consent survives the real client/CLI request serialization."""

import json
from unittest.mock import Mock

import pytest
from click.testing import CliRunner
from pydantic import ValidationError

from edsl.coop import Coop, HumanSurveyNotificationHandler
from edsl.coop.coop_humanize_notifications import (
    ExpectedParrotTemplate,
    OwnerEmailRouteConfig,
)


@pytest.fixture
def client(monkeypatch):
    coop = Coop(api_key="test-key", url="https://example.invalid", interactive=False)
    response = Mock(status_code=200, headers={})
    response.json.return_value = {"callback_uuid": "callback-id", "routes": []}
    send = Mock(return_value=response)
    monkeypatch.setattr(coop, "_send_server_request", send)
    return coop, send


@pytest.mark.parametrize("enabled", [False, True])
@pytest.mark.parametrize("as_dict", [False, True])
def test_owner_route_opt_in_reaches_callback_request(client, enabled, as_dict):
    coop, send = client
    route = OwnerEmailRouteConfig(
        delivery_template=ExpectedParrotTemplate(name="owner_transcript"),
        include_summary=enabled,
    )
    coop.create_human_survey_callback(
        human_survey_uuid="survey-id",
        name="Owner response",
        callback_type="human_survey.response_submitted",
        routes=[route.model_dump() if as_dict else route],
    )
    assert send.call_args.kwargs["payload"]["routes"][0]["include_summary"] is enabled


def test_transcript_helper_keeps_generation_off_by_default(client):
    coop, send = client
    handler = HumanSurveyNotificationHandler("survey-id", coop=coop)
    handler.create_transcript_callback(name="Transcript", recipient="owner")
    payload = send.call_args.kwargs["payload"]
    assert payload["callback_type"] == "human_survey.response_submitted"
    assert payload["routes"][0]["include_summary"] is False
    assert payload["routes"][0]["delivery_template"]["name"] == "owner_transcript"


def test_transcript_helper_preserves_explicit_opt_in(client):
    coop, send = client
    HumanSurveyNotificationHandler("survey-id", coop=coop).create_transcript_callback(
        name="Transcript and summary",
        recipient="owner",
        include_summary=True,
    )
    assert send.call_args.kwargs["payload"]["routes"][0]["include_summary"] is True


def test_respondent_transcripts_stay_unchanged_and_reject_summaries(client):
    coop, send = client
    handler = HumanSurveyNotificationHandler("survey-id", coop=coop)
    handler.create_transcript_callback(name="Respondent transcript")
    payload = send.call_args.kwargs["payload"]
    assert payload["callback_type"] == "human_survey_respondent.response_submitted"
    assert "include_summary" not in payload["routes"][0]
    send.reset_mock()
    with pytest.raises(ValueError, match="only supported for owner"):
        handler.create_transcript_callback(name="Invalid", include_summary=True)
    send.assert_not_called()


@pytest.mark.parametrize("value", ["true", "false", 1, 0, None])
def test_summary_consent_requires_a_boolean_before_sending(client, value):
    coop, send = client
    with pytest.raises(ValidationError):
        coop.create_human_survey_callback(
            human_survey_uuid="survey-id",
            name="Invalid consent",
            callback_type="human_survey.response_submitted",
            routes=[
                {
                    "channel": "email",
                    "subtype": "owner",
                    "delivery_template": {
                        "source": "expected_parrot",
                        "name": "owner_transcript",
                    },
                    "include_summary": value,
                }
            ],
        )
    with pytest.raises(ValueError, match="must be a boolean"):
        HumanSurveyNotificationHandler(
            "survey-id", coop=coop
        ).create_transcript_callback(
            name="Invalid consent",
            recipient="owner",
            include_summary=value,
        )
    send.assert_not_called()


def test_cli_routes_file_preserves_summary_consent(client, monkeypatch, tmp_path):
    import edsl.coop
    import edsl.__main__ as cli_module

    coop, send = client
    monkeypatch.setattr(edsl.coop, "Coop", lambda: coop)
    path = tmp_path / "routes.json"
    path.write_text(
        json.dumps(
            [
                {
                    "channel": "email",
                    "subtype": "owner",
                    "delivery_template": {
                        "source": "expected_parrot",
                        "name": "owner_transcript",
                    },
                    "include_summary": True,
                }
            ]
        )
    )
    result = CliRunner().invoke(
        cli_module.app,
        [
            "humanize",
            "callbacks",
            "create",
            "survey-id",
            "--name",
            "Summary",
            "--type",
            "human_survey.response_submitted",
            "--routes",
            str(path),
        ],
    )
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["status"] == "ok"
    assert send.call_args.kwargs["payload"]["routes"][0]["include_summary"] is True


def test_raw_respondent_summary_is_rejected_before_sending(client):
    coop, send = client
    with pytest.raises(ValidationError, match="only supported for owner"):
        HumanSurveyNotificationHandler("survey-id", coop=coop).create_callback(
            name="Invalid",
            callback_type="human_survey_respondent.response_submitted",
            routes=[{"channel": "email", "subtype": "respondent", "include_summary": True}],
        )
    send.assert_not_called()
