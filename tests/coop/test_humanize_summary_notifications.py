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


@pytest.fixture(params=["create", "route-add"])
def callback_cli(client, monkeypatch, request):
    import edsl.coop
    import edsl.__main__ as cli_module

    coop, send = client
    monkeypatch.setattr(edsl.coop, "Coop", lambda: coop)
    create = request.param == "create"
    args = ["humanize", "callbacks", request.param, "survey-id"]
    args.extend(
        ["--name", "Response", "--type", "human_survey.response_submitted"]
        if create else ["callback-id"]
    )

    def run(*options, valid=True):
        result = CliRunner().invoke(cli_module.app, [*args, *options])
        if not valid:
            assert result.exit_code != 0, result.output
            assert json.loads(result.output)["status"] == "error"
            send.assert_not_called()
            return
        assert result.exit_code == 0, result.output
        assert json.loads(result.output)["status"] == "ok"
        send.assert_called_once()
        payload = send.call_args.kwargs["payload"]
        if create:
            assert len(payload["routes"]) == 1
            return payload["routes"][0]
        return payload

    return run, "--routes" if create else "--route"


@pytest.mark.parametrize(
    "options,template,enabled",
    [
        (["--owner-email-template", "owner_response_received"], "owner_response_received", False),
        (["--owner-email-template", "owner_transcript"], "owner_transcript", False),
        (["--owner-email-template", "owner_transcript", "--include-summary"], "owner_transcript", True),
        (["--owner-summary-only"], None, True),
    ],
)
def test_cli_owner_email_choices(callback_cli, options, template, enabled):
    run, _ = callback_cli
    route = run(*options, "--subject", "Study")
    assert route["subtype"] == "owner"
    assert route["subject"] == "Study"
    assert route.get("include_summary", False) is enabled
    if template:
        assert route["delivery_template"]["name"] == template
    else:
        html = route["delivery_template"]["html"]
        assert "{{ transcript_summary }}" in html
        assert "{{ transcript }}" not in html


@pytest.mark.parametrize(
    "options",
    [
        ["--include-summary"],
        ["--include-summary", "--owner-email-template", "owner_response_received"],
        ["--include-summary", "--respondent-email-template", "respondent_transcript"],
        ["--owner-summary-only", "--respondent-email-template", "respondent_transcript"],
        ["--owner-summary-only", "--owner-email-template", "owner_transcript"],
        ["--owner-summary-only", "--include-summary"],
    ],
)
def test_cli_rejects_incompatible_summary_options(callback_cli, options):
    run, _ = callback_cli
    run(*options, valid=False)


def test_cli_summary_options_cannot_override_a_route_file(callback_cli, tmp_path):
    run, flag = callback_cli
    path = tmp_path / "route.json"
    path.write_text(json.dumps({"channel": "email", "subtype": "respondent"}))
    run(flag, str(path), "--owner-summary-only", valid=False)
    run(flag, str(path), "--owner-email-template", "owner_transcript", "--include-summary", valid=False)


@pytest.mark.parametrize("subtype,consent", [("owner", True), ("owner", "true"), ("respondent", True)])
def test_cli_routes_file_preserves_summary_consent(callback_cli, tmp_path, subtype, consent):
    run, flag = callback_cli
    path = tmp_path / "routes.json"
    route = {
        "channel": "email",
        "subtype": subtype,
        "delivery_template": {"source": "expected_parrot", "name": f"{subtype}_transcript"},
        "include_summary": consent,
    }
    path.write_text(json.dumps([route] if flag == "--routes" else route))
    if subtype == "owner" and consent is True:
        assert run(flag, str(path))["include_summary"] is True
    else:
        run(flag, str(path), valid=False)


def test_cli_get_exposes_saved_summary_setting(client, monkeypatch):
    import edsl.coop
    import edsl.__main__ as cli_module

    coop, send = client
    monkeypatch.setattr(edsl.coop, "Coop", lambda: coop)
    send.return_value.json.return_value = {
        "is_active": True,
        "routes": [{"subtype": "owner", "config": {"include_summary": True}}],
    }
    result = CliRunner().invoke(
        cli_module.app, ["humanize", "callbacks", "get", "survey-id", "callback-id"]
    )
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)["data"]
    assert data["is_active"] is True
    assert data["routes"][0]["config"]["include_summary"] is True


def test_raw_respondent_summary_is_rejected_before_sending(client):
    coop, send = client
    with pytest.raises(ValidationError, match="only supported for owner"):
        HumanSurveyNotificationHandler("survey-id", coop=coop).create_callback(
            name="Invalid",
            callback_type="human_survey_respondent.response_submitted",
            routes=[{"channel": "email", "subtype": "respondent", "include_summary": True}],
        )
    send.assert_not_called()
