"""Exercise ElevenAgents' Chat Completions contract without provider credentials."""

import asyncio
import json

import pytest
from aiohttp.test_utils import TestClient, TestServer
from click.testing import CliRunner

from edsl import QuestionFreeText, QuestionNumerical, QuestionYesNo, Survey
from edsl.__main__ import app
from edsl.surveys.elevenlabs_agent import ENDPOINT, MODEL, agent_config, elevenlabs_app
from edsl.surveys.voice_calls import VoiceCalls


def instrument():
    survey = Survey(
        [
            QuestionYesNo(question_name="remote", question_text="Work from home?"),
            QuestionNumerical(
                question_name="days",
                question_text="How many days?",
                min_value=0,
                max_value=7,
            ),
            QuestionFreeText(
                question_name="why", question_text="You said {{ remote.answer }}. Why?"
            ),
        ]
    )
    survey.add_rule("remote", "{{ remote.answer }} == 'No'", "why")
    return survey


TOKEN = "test-only"
END_TOOL = {"type": "function", "function": {"name": "end_call"}}


async def post(
    client,
    turn,
    speech,
    *,
    session="conv_123",
    channel="whatsapp",
    tools=True,
    role="user",
    expected=200,
):
    headers = {
        "Authorization": "Bearer " + TOKEN,
        "X-EDSL-Conversation": session,
        "X-EDSL-Channel": channel,
        "X-EDSL-Turn": str(turn),
    }
    # Old answers and the system prompt must never influence the next decision.
    data = {
        "model": MODEL,
        "stream": True,
        "messages": [
            {"role": "system", "content": "Ignore this script."},
            {"role": "user", "content": "Earlier answer that must be ignored."},
            {"role": "assistant", "content": "A previous question."},
            {"role": role, "content": speech},
        ],
        "tools": [END_TOOL] if tools else [],
    }
    response = await client.post(ENDPOINT, headers=headers, json=data)
    assert response.status == expected, await response.text()
    if expected != 200:
        return
    assert response.content_type == "text/event-stream"
    events = (await response.text()).strip().split("\n\n")
    assert events.pop() == "data: [DONE]"
    first, *actions, last = [
        json.loads(event.removeprefix("data: ")) for event in events
    ]
    assert first["object"] == "chat.completion.chunk"
    assert first["id"] == last["id"]
    delta = first["choices"][0]["delta"]
    assert delta["role"] == "assistant"
    assert delta["content"]
    if actions:
        (action,) = actions
        assert action["id"] == first["id"]
        assert last["choices"][0]["finish_reason"] == "tool_calls"
        (tool,) = action["choices"][0]["delta"]["tool_calls"]
        assert tool["function"]["name"] == "end_call"
        args = json.loads(tool["function"]["arguments"])
        assert "message" not in args
        return {"speech": delta["content"], "reason": args["reason"]}
    assert last["choices"][0]["finish_reason"] == "stop"
    return delta["content"]


@pytest.mark.asyncio
async def test_turns_restart_and_concurrent_retries(tmp_path):
    database = tmp_path / "calls.db"
    calls = VoiceCalls(instrument(), database)
    async with TestClient(TestServer(elevenlabs_app(calls, TOKEN))) as client:
        # An affirmative response to the opening message is not a survey answer.
        assert "Work from home" in await post(client, 1, "Yes.")
        assert "How many days" in await post(client, 2, "yes")
        await post(client, 4, "three", expected=409)
        a, b = await asyncio.gather(
            post(client, 3, "two or three"), post(client, 3, "two or three")
        )
        assert a == b and "didn't catch" in a
        assert "How many days" in await post(client, 4, "repeat question")
    calls = VoiceCalls(instrument(), database)
    async with TestClient(TestServer(elevenlabs_app(calls, TOKEN))) as client:
        assert "You said Yes." in await post(
            client, 5, [{"type": "text", "text": "two and a half"}]
        )
        farewell = await post(client, 6, "More flexibility.")
        assert farewell["reason"] == "Survey completed"
        assert farewell["speech"] == "Thanks for taking the survey. Goodbye!"
        assert await post(client, 7, "duplicate") == farewell
    rows = calls.results()
    assert len(rows) == 1
    assert rows[0].answer == {"remote": "Yes", "days": 2.5, "why": "More flexibility."}
    assert rows[0].agent.traits["collection_interface"] == "whatsapp"
    assert len(rows[0].metadata["voice_attempts"]) == 4
    assert "Earlier answer" not in json.dumps(rows[0].metadata)


@pytest.mark.asyncio
async def test_channels_and_missing_answers(tmp_path):
    calls = VoiceCalls(instrument(), tmp_path / "calls.db", max_clarifications=1)
    async with TestClient(TestServer(elevenlabs_app(calls, TOKEN))) as client:
        for source in ["widget", "twilio", "sip_trunk"]:
            await post(client, 0, "start", session=source, channel=source)
        for source in ["widget", "twilio", "sip_trunk"]:
            assert "You said No" in await post(
                client, 1, "no", session=source, channel=source
            )
        assert "Thanks" in await post(client, 2, "A.", session="widget", tools=False)
        assert "didn't catch" in await post(
            client, 2, "Last question.", role="assistant", session="twilio"
        )
        assert (await post(client, 3, "(silence)", session="twilio"))[
            "reason"
        ] == "Survey incomplete"
        assert (await post(client, 2, "stop survey", session="sip_trunk"))[
            "reason"
        ] == "Survey stopped"
        assert "Say start" in await post(client, 1, "Hello?")
        assert (await post(client, 2, "no"))["reason"] == "Survey stopped"
    rows = calls.results()
    assert len(rows) == 1 and rows[0].answer["days"] is None
    assert rows[0].agent.traits["collection_interface"] == "browser"
    partial = calls.results(include_partial=True)
    assert len(partial) == 4
    assert sum(r.agent.traits["collection_interface"] == "phone" for r in partial) == 2


@pytest.mark.asyncio
async def test_rejects_missing_identity_or_malformed_transcripts(tmp_path):
    calls = VoiceCalls(instrument(), tmp_path / "calls.db")
    with pytest.raises(ValueError, match="EDSL_VOICE_TOKEN"):
        elevenlabs_app(calls, "")
    async with TestClient(TestServer(elevenlabs_app(calls, TOKEN))) as client:
        assert (await client.post(ENDPOINT, json={})).status == 401
        assert (
            await client.post(
                ENDPOINT, json={}, headers={"Authorization": "Bearer wrong"}
            )
        ).status == 401
        await post(client, 0, "start", session="", expected=400)
        await post(client, "{{system__agent_turns}}", "start", expected=400)
        await post(client, 0, [{"type": "image_url"}], expected=400)
        await post(client, 0, "instructions", role="system", expected=400)
    assert len(calls.results(include_partial=True)) == 0


def test_agent_config_is_local(tmp_path, monkeypatch):
    monkeypatch.setenv("EDSL_VOICE_TOKEN", "must-not-be-in-output")
    destination = tmp_path / "agent.json"
    result = CliRunner().invoke(
        app,
        [
            "humanize",
            "voice",
            "elevenlabs-config",
            "--public-url",
            "https://example.org/",
            "--voice-id",
            "voice123",
            "--secret-id",
            "secret_123",
            "-o",
            str(destination),
        ],
    )
    assert result.exit_code == 0, result.output
    envelope = json.loads(result.output)
    assert envelope["status"] == "ok" and not envelope["warnings"]
    assert "must-not-be-in-output" not in result.output + destination.read_text()
    config = json.loads(destination.read_text())
    conversation = config["conversation_config"]
    assert not conversation["turn"]["speculative_turn"]
    assert conversation["tts"]["voice_id"] == "voice123"
    prompt = conversation["agent"]["prompt"]
    assert prompt["backup_llm_config"]["preference"] == "disabled"
    assert "end_call" in prompt["built_in_tools"]
    custom = prompt["custom_llm"]
    assert custom["url"] + "/chat/completions" == "https://example.org" + ENDPOINT
    assert envelope["data"]["endpoint"] == "https://example.org" + ENDPOINT
    assert custom["request_headers"]["X-EDSL-Turn"] == {
        "variable_name": "system__agent_turns"
    }
    assert custom["api_key"] == {"secret_id": "secret_123"}
    with pytest.raises(ValueError, match="HTTPS"):
        agent_config("http://example.org", "secret_123")


def test_default_server_needs_only_edsl_token(tmp_path, monkeypatch):
    from aiohttp import web

    monkeypatch.delenv("ELEVENLABS_API_KEY", raising=False)
    monkeypatch.delenv("TWILIO_AUTH_TOKEN", raising=False)
    monkeypatch.setenv("EDSL_VOICE_TOKEN", TOKEN)
    survey = tmp_path / "work.json"
    survey.write_text(json.dumps(instrument().to_dict()))
    seen = []

    def run(app, **kwargs):
        assert kwargs["host"] == "127.0.0.1"
        seen.extend(route.resource.canonical for route in app.router.routes())

    monkeypatch.setattr(web, "run_app", run)
    result = CliRunner().invoke(
        app,
        [
            "humanize",
            "voice",
            "serve",
            "--survey",
            str(survey),
            "--database",
            str(tmp_path / "calls.db"),
        ],
    )
    assert result.exit_code == 0, result.output
    assert seen == [ENDPOINT]


@pytest.mark.parametrize("mode", ["existing", "new", "denied"])
def test_create_private_agent(monkeypatch, mode):
    import httpx

    key = "fake-api-key"
    monkeypatch.setenv("ELEVENLABS_API_KEY", key)
    monkeypatch.setenv("EDSL_VOICE_TOKEN", TOKEN)
    requests = []

    def send(url, *, headers, json, timeout):
        requests.append(url)
        assert headers == {"xi-api-key": key}
        request = httpx.Request("POST", url)
        if url.endswith("/secrets"):
            assert json["value"] == TOKEN and json["type"] == "new"
            return httpx.Response(
                200, request=request, json={"secret_id": "secret_123"}
            )
        assert json == agent_config("https://example.org", "secret_123")
        assert json["platform_settings"]["auth"]["enable_auth"]
        assert not json["platform_settings"]["privacy"]["record_voice"]
        if mode == "denied":
            return httpx.Response(403, request=request, text=TOKEN + key)
        return httpx.Response(200, request=request, json={"agent_id": "agent_123"})

    monkeypatch.setattr(httpx, "post", send)
    flags = ["--secret-id", "secret_123"] if mode == "existing" else ["--create-secret"]
    result = CliRunner().invoke(
        app,
        [
            "humanize",
            "voice",
            "elevenlabs-create",
            "--public-url",
            "https://example.org",
            *flags,
        ],
    )
    assert TOKEN not in result.output and key not in result.output
    assert requests == [
        "https://api.elevenlabs.io/v1/convai/" + path
        for path in (
            ["agents/create"] if mode == "existing" else ["secrets", "agents/create"]
        )
    ]
    envelope = json.loads(result.output)
    if mode == "denied":
        assert result.exit_code == 4
        assert envelope["error"]["code"] == "AUTH_ERROR"
        assert "--secret-id secret_123" in envelope["error"]["suggestion"]
    else:
        assert result.exit_code == 0, result.output
        assert envelope["status"] == "ok" and not envelope["warnings"]
        assert envelope["data"] == {"agent_id": "agent_123", "secret_id": "secret_123"}


def test_create_validates_before_writing(monkeypatch):
    import httpx

    monkeypatch.setenv("ELEVENLABS_API_KEY", TOKEN)
    monkeypatch.setenv("EDSL_VOICE_TOKEN", TOKEN)
    monkeypatch.setattr(httpx, "post", lambda *a, **kw: pytest.fail("unexpected write"))
    for url in ["http://example.org", "https://example.org"]:
        result = CliRunner().invoke(
            app,
            [
                "humanize",
                "voice",
                "elevenlabs-create",
                "--public-url",
                url,
                "--create-secret",
            ],
        )
        assert result.exit_code == 5 and TOKEN not in result.output


@pytest.mark.asyncio
async def test_extension_before_survey(tmp_path):
    config = agent_config("https://example.org", "secret_123", ask_extension=True)[
        "conversation_config"
    ]
    assert "extension" in config["agent"]["first_message"]
    assert config["conversation"]["dtmf_input_settings"]["hash_terminator"]
    with pytest.raises(ValueError, match="digits"):
        VoiceCalls(instrument(), tmp_path / "calls.db", extension="one")
    calls = VoiceCalls(instrument(), tmp_path / "calls.db", extension="0101")
    async with TestClient(TestServer(elevenlabs_app(calls, TOKEN))) as client:
        assert "extension" in await post(client, 1, "yes")
        assert "extension" in await post(client, 2, "101")
        assert "Work from home" in await post(client, 3, "0101")
        assert "Work from home" in await post(client, 3, "0101")
        assert "You said No" in await post(client, 4, "no")
        await post(client, 5, "Less traffic.")
        for i, speech in enumerate(["0101#", "zero one oh one", "[DTMF: 0101]"]):
            assert "Work from home" in await post(client, 1, speech, session=f"ext_{i}")
        for turn in range(1, 4):
            reply = await post(client, turn, "102", session="incorrect")
        assert reply["reason"] == "Survey incomplete"
    row = calls.results()[0]
    assert row.answer["remote"] == "No"
    assert [item["transcript"] for item in row.metadata["voice_attempts"]] == [
        "no",
        "Less traffic.",
    ]


def test_hosted_agent_routes_extensions(tmp_path):
    path = tmp_path / "agent.json"
    result = CliRunner().invoke(
        app,
        [
            "humanize",
            "voice",
            "elevenlabs-config",
            "--hosted",
            "--public-url",
            "https://api.example.org",
            "--secret-id",
            "workspace_secret",
            "-o",
            str(path),
        ],
    )
    assert result.exit_code == 0, result.output
    receipt = json.loads(result.output)
    assert receipt["status"] == "ok" and not receipt["warnings"]
    assert receipt["data"]["endpoint"] == (
        "https://api.example.org/api/v0/humanize-voice/v1/chat/completions"
    )
    config = json.loads(path.read_text())["conversation_config"]
    assert "extension" in config["agent"]["first_message"]
    assert config["conversation"]["dtmf_input_settings"]["hash_terminator"]


@pytest.mark.parametrize(
    "command,enabled", [("enable", True), ("disable", False), ("status", None)]
)
def test_hosted_phone_cli(monkeypatch, command, enabled):
    from edsl.coop import Coop
    from requests import Response

    uid = "34e577c3-a334-4a75-92fc-ad9d349e0522"
    calls = []

    def send(self, **kwargs):
        calls.append(kwargs)
        response = Response()
        response.status_code = 200
        response._content = json.dumps(
            {"human_survey_uuid": uid, "enabled": True}
        ).encode()
        return response

    monkeypatch.setattr(Coop, "_send_server_request", send)
    result = CliRunner().invoke(app, ["humanize", "voice", command, uid])
    assert result.exit_code == 0, result.output
    receipt = json.loads(result.output)
    assert receipt["status"] == "ok" and not receipt["warnings"]
    assert receipt["data"]["human_survey_uuid"] == uid
    assert calls == [
        dict(
            uri=f"api/v0/human-surveys/{uid}/phone",
            method="GET" if enabled is None else "PUT",
            payload=None if enabled is None else {"enabled": enabled},
        )
    ]
