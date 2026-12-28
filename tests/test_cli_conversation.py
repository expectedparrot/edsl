import json
from unittest.mock import Mock
from uuid import uuid4

import pytest
from click.testing import CliRunner

from edsl.__main__ import app
from edsl.coop import Coop

SURVEY, LINK = str(uuid4()), str(uuid4())


def run(*args, fail=False):
    result = CliRunner().invoke(app, ["humanize", "conversation", *map(str, args)])
    assert (result.exit_code != 0) == fail, (result.output, result.exception)
    receipt = json.loads(result.stdout)
    return receipt.get("data", receipt)


@pytest.fixture
def client(monkeypatch):
    client = Mock()
    client.create_conversation_link.return_value = {"uuid": LINK, "url": "https://x"}
    client.list_conversation_links.return_value = [{"uuid": LINK}]
    client.update_conversation_link.return_value = {"uuid": LINK}
    monkeypatch.setattr("edsl.cli_commands.conversation._client", lambda: client)
    return client


def test_create_and_list(client):
    assert run("create", SURVEY)["url"] == "https://x"
    client.create_conversation_link.assert_called_once_with(
        SURVEY,
        name=None,
        live_calls=False,
        limit=1000,
        interviewer_model=None,
        extractor_model=None,
    )
    run("create", SURVEY, "--live-calls", "--limit", 50, "--name", "Pilot")
    sent = client.create_conversation_link.call_args.kwargs
    assert (sent["live_calls"], sent["limit"], sent["name"]) == (True, 50, "Pilot")
    assert run("list", SURVEY)["links"] == [{"uuid": LINK}]


def test_update_finds_the_only_link(client):
    update = client.update_conversation_link
    run("pause", SURVEY)
    update.assert_called_with(SURVEY, LINK, active=False)
    run("resume", SURVEY)
    update.assert_called_with(SURVEY, LINK, active=True)
    run("update", SURVEY, "--no-live-calls")
    update.assert_called_with(SURVEY, LINK, name=None, live_calls=False, limit=None)
    count = update.call_count
    run("update", SURVEY, fail=True)
    client.list_conversation_links.return_value = [{"uuid": LINK}, {"uuid": "other"}]
    run("pause", SURVEY, fail=True)
    assert update.call_count == count
    run("pause", SURVEY, "--link", LINK)
    update.assert_called_with(SURVEY, LINK, active=False)


def test_client_requests(monkeypatch):
    client = Coop(api_key="test")
    send = Mock(return_value=Mock(json=lambda: {"uuid": LINK}))
    monkeypatch.setattr(client, "_send_server_request", send)
    monkeypatch.setattr(client, "_resolve_server_response", Mock())
    base = f"api/v0/human-surveys/{SURVEY}/conversation-links"

    client.create_conversation_link(SURVEY, extractor_model="claude-sonnet-4-6")
    assert send.call_args.kwargs == {
        "uri": base,
        "method": "POST",
        "payload": {
            "live_calls": False,
            "limit": 1000,
            "extractor": {"service": "anthropic", "name": "claude-sonnet-4-6"},
        },
    }
    client.list_conversation_links(SURVEY)
    assert send.call_args.kwargs == {"uri": base, "method": "GET"}
    # False is a change. None is not.
    client.update_conversation_link(SURVEY, LINK, active=False)
    assert send.call_args.kwargs == {
        "uri": f"{base}/{LINK}",
        "method": "PATCH",
        "payload": {"active": False},
    }
    with pytest.raises(ValueError):
        client.update_conversation_link(SURVEY, LINK)
