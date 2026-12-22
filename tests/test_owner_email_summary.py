"""AI summaries on owner emails: the routes sent by the Python helpers and the CLI."""

import json

import pytest
from click.testing import CliRunner

import edsl.__main__ as cli_module
import edsl.coop
from edsl.coop.coop_humanize_notifications import (
    HumanSurveyNotificationHandler,
    serialize_routes,
)

ON = {"enabled": True}


@pytest.fixture
def sent(monkeypatch):
    """The callback routes sent, as serialized for the API."""
    routes_sent = []

    class FakeCoop:
        def create_human_survey_callback(self, human_survey_uuid, routes=None, **_):
            routes_sent.extend(serialize_routes(routes, callback=True))
            return {"callback_uuid": "callback-uuid"}

        def add_human_survey_callback_route(self, human_survey_uuid, uuid, route):
            routes_sent.extend(serialize_routes([route], callback=True))
            return {"route_uuid": "route-uuid"}

    monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)
    return routes_sent


@pytest.fixture
def handler(sent):
    handler = HumanSurveyNotificationHandler.__new__(HumanSurveyNotificationHandler)
    handler._coop = edsl.coop.Coop()
    handler.human_survey_uuid = "survey-uuid"
    return handler


def test_python_helpers_add_a_summary_only_when_asked(handler, sent):
    handler.create_owner_response_callback("A")
    handler.create_transcript_callback("B", recipient="owner")
    handler.create_owner_response_callback("C", summary=True)
    handler.create_transcript_callback("D", recipient="owner", summary=True)
    assert [route.get("summary") for route in sent] == [None, None, ON, ON]


def test_respondent_transcript_has_no_summary(handler, sent):
    with pytest.raises(ValueError, match="recipient='owner'"):
        handler.create_transcript_callback("A", summary=True)
    assert sent == []


CREATE = ["callbacks", "create", "survey", "--name", "A"]
CREATE += ["--type", "human_survey.response_submitted"]
ROUTE_ADD = ["callbacks", "route-add", "survey", "callback"]


@pytest.mark.parametrize("command", [CREATE, ROUTE_ADD])
def test_cli_summary(command, sent):
    args = ["--owner-email-template", "owner_response_summary", "--summary"]
    result = CliRunner().invoke(cli_module.app, ["humanize", *command, *args])
    assert result.exit_code == 0, result.output
    assert sent[0]["delivery_template"]["name"] == "owner_response_summary"
    assert sent[0]["summary"] == ON


@pytest.mark.parametrize("command", [CREATE, ROUTE_ADD])
def test_cli_summary_needs_an_owner_email(command, sent):
    args = ["--respondent-email-template", "respondent_transcript", "--summary"]
    result = CliRunner().invoke(cli_module.app, ["humanize", *command, *args])
    assert result.exit_code != 0
    assert "--owner-email-template" in json.dumps(result.output)
    assert sent == []
