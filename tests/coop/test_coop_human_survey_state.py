import json
from unittest.mock import MagicMock
from uuid import UUID

import pytest
from click.testing import CliRunner

import edsl.__main__ as cli_module
import edsl.coop
from edsl.coop.coop import Coop

SURVEY = "survey-uuid"
RESPONSE = UUID("5bef6292-c488-4de8-bdb9-aa6d4973986b")
EVENTS = [
    {"id": f"e{n}", "machine": "quota", "result": "read" if n % 2 else "applied"}
    for n in range(1, 6)
]
SCOPES = [{"key": json.dumps(code), "value": code} for code in ("US", "CA", "MX")]


@pytest.fixture
def coop(monkeypatch):
    """A Coop whose server has three scopes and five events, and records requests."""
    coop = Coop.__new__(Coop)
    coop.requests = []

    def send(uri, method, params):
        assert method == "GET"
        path = uri.removeprefix(f"api/v0/human-surveys/{SURVEY}/state").strip("/")
        coop.requests.append((path, params))
        response = MagicMock()
        if not path:
            response.json.return_value = {"scope": None, "machines": [], "summary": {}}
            return response
        rows, name = (SCOPES, "key") if path == "scopes" else (EVENTS, "id")
        start = (
            [row[name] for row in rows].index(params["after"]) + 1
            if ("after" in params)
            else 0
        )
        found = rows[start : start + params["limit"]]
        response.json.return_value = {
            path: found,
            "next_cursor": found[-1][name] if found else params.get("after"),
            "has_more": start + len(found) < len(rows),
        }
        return response

    coop._send_server_request = send
    coop._resolve_server_response = MagicMock()
    monkeypatch.setattr(edsl.coop, "Coop", lambda: coop)
    return coop


def run(*args):
    result = CliRunner().invoke(cli_module.app, ["humanize", "state", *args])
    return result, json.loads(result.output)


def test_current_state(coop):
    assert coop.get_human_survey_state(SURVEY)["scope"] is None
    coop.get_human_survey_state(SURVEY, scope='"US"', preview=True)
    assert coop.requests == [
        ("", {"preview": "false"}),
        ("", {"preview": "true", "scope": '"US"'}),
    ]


def test_batches_are_followed_to_the_end_with_the_same_filters(coop):
    batches = coop._iter_human_survey_state_event_batches(
        SURVEY, limit=2, result="read", preview=True
    )
    assert [row for batch in batches for row in batch["events"]] == EVENTS
    asked = {"limit": 2, "result": "read", "preview": "true"}
    assert [params for _, params in coop.requests] == [
        asked,
        {**asked, "after": "e2"},
        {**asked, "after": "e4"},
    ]
    scopes = coop._iter_human_survey_state_scope_batches(SURVEY, limit=2)
    assert [row for batch in scopes for row in batch["scopes"]] == SCOPES


def test_get_all_passes_every_filter(coop):
    assert coop.get_all_human_survey_state_scopes(SURVEY, preview=True) == SCOPES
    events = coop.get_all_human_survey_state_events(
        SURVEY,
        after="e3",
        response_uuid=RESPONSE,
        machine="quota",
        scope='"US"',
        result="applied",
    )
    assert events == EVENTS[3:]
    assert coop.requests == [
        ("scopes", {"limit": 200, "preview": "true"}),
        (
            "events",
            {
                "limit": 200,
                "preview": "false",
                "after": "e3",
                "response_uuid": str(RESPONSE),
                "machine": "quota",
                "scope": '"US"',
                "result": "applied",
            },
        ),
    ]


def test_current_command(coop):
    result, body = run("current", SURVEY, "--scope", '"US"', "--preview")
    assert result.exit_code == 0
    assert body["data"]["machines"] == []
    assert coop.requests == [("", {"preview": "true", "scope": '"US"'})]


def test_scopes_command(coop):
    result, body = run("scopes", SURVEY, "--limit", "2")
    assert result.exit_code == 0
    assert body["data"] == {
        "scopes": SCOPES[:2],
        "next_cursor": '"CA"',
        "has_more": True,
    }


def test_events_command_saves_every_event(coop, tmp_path):
    path = tmp_path / "events.jsonl"
    args = ("--machine", "quota", "--response", str(RESPONSE), "--result", "read")
    result, body = run(
        "events", SURVEY, *args, "--all", "--limit", "2", "-o", str(path)
    )
    assert result.exit_code == 0
    assert body["data"]["event_count"] == 5
    assert [json.loads(line) for line in path.read_text().splitlines()] == EVENTS
    assert len(coop.requests) == 3
    for _, params in coop.requests:
        assert params["machine"] == "quota"
        assert params["response_uuid"] == str(RESPONSE)
        assert params["result"] == "read"


@pytest.mark.parametrize("command", ["scopes", "events"])
def test_all_requires_an_output_file(coop, command):
    result, _ = run(command, SURVEY, "--all")
    assert result.exit_code == cli_module.EXIT_USAGE
    assert coop.requests == []
