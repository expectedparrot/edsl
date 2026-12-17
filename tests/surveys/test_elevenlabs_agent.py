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
    invite=None,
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
    path = ENDPOINT
    if invite is not None:
        path = "/v1/outbound/chat/completions"
        headers["X-EDSL-Invitation"] = invite
    response = await client.post(path, headers=headers, json=data)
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
    assert seen == ["/v1/interview", ENDPOINT, "/v1/outbound/chat/completions"]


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


@pytest.mark.parametrize("channel", ["phone", "whatsapp"])
@pytest.mark.asyncio
async def test_outbound_survey(tmp_path, monkeypatch, channel):
    import httpx
    from uuid import uuid4
    from edsl.surveys import voice_outbound as out

    database = tmp_path / "calls.db"
    calls = VoiceCalls(instrument(), database, extension="101")
    respondent = str(uuid4())
    destination = "+12025550101" if channel == "phone" else "12025550101"
    config = agent_config("https://example.org", "secret_123", outbound=True)
    conversation = config["conversation_config"]
    assert "extension" not in conversation["agent"]["first_message"].lower()
    assert "conversation" not in conversation
    received = []

    def get(url, **kwargs):
        return httpx.Response(200, request=httpx.Request("GET", url), json=config)

    def send(url, headers, json, timeout):
        received.append((url, json))
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={"success": True, "conversation_id": "conv_test"},
        )

    monkeypatch.setattr(httpx, "get", get)
    monkeypatch.setattr(httpx, "post", send)
    monkeypatch.setenv("ELEVENLABS_API_KEY", "test-only")
    args = [
        "humanize",
        "voice",
        "call",
        "--database",
        str(database),
        "--respondent",
        respondent,
        "--agent-id",
        "agent_test",
        "--phone-number-id",
        "number_test",
        "--channel",
        channel,
        "--to",
        destination,
    ]
    if channel == "whatsapp":
        args += ["--template", "permission", "--language", "en"]
    runner = CliRunner()
    preview = runner.invoke(app, args)
    assert preview.exit_code == 0, preview.output
    assert json.loads(preview.output)["data"]["preview"] and not received
    sent = runner.invoke(app, args + ["--confirm"])
    assert sent.exit_code == 0, sent.output
    assert json.loads(sent.output)["data"]["accepted"]
    assert destination not in sent.output
    ((url, body),) = received
    assert url.endswith(
        ("/twilio" if channel == "phone" else "/whatsapp") + "/outbound-call"
    )
    if channel == "whatsapp":
        assert body["whatsapp_call_permission_request_template_name"] == "permission"
        assert body["whatsapp_user_id"] == destination
    else:
        assert body["to_number"] == destination and not body["call_recording_enabled"]
    assert respondent not in json.dumps(body)
    ref = body["conversation_initiation_client_data"]["dynamic_variables"][out.VARIABLE]
    assert ref not in sent.output
    assert not calls.results(include_partial=True)
    async with TestClient(TestServer(elevenlabs_app(calls, TOKEN))) as client:
        await post(client, 1, "yes", invite="", expected=409)
        assert "extension" in await post(client, 1, "yes", session="inbound")
        assert "yes or no" in await post(client, 1, "hello", invite=ref)
        await post(client, 2, "yes", invite=ref, session="other", expected=409)
        assert "Work from home" in await post(client, 2, "yes", invite=ref)
        assert "Work from home" in await post(client, 2, "no", invite=ref)
        assert "Why?" in await post(client, 3, "No", invite=ref)
        final = await post(client, 4, "I like it.", invite=ref)
        assert "Thanks" in final["speech"]
        assert final == await post(client, 4, "No", invite=ref)
        other = out.reserve_local(database, channel)
        assert (
            "stopped"
            in (await post(client, 1, "no thanks", invite=other, session="conv_new"))[
                "reason"
            ]
        )
    results = calls.results()
    assert len(results) == 1
    assert results[0].answer["remote"] == "No"
    assert results[0].agent.traits["respondent_uuid"] == respondent
    assert results[0].agent.traits["collection_interface"] == channel


def test_expired_invitation_and_invalid_destination(tmp_path, monkeypatch):
    from edsl.surveys import voice_outbound as out

    database = tmp_path / "calls.db"
    calls = VoiceCalls(instrument(), database, extension="101")
    ref = out.reserve_local(database, "phone")
    monkeypatch.setattr(out.time, "time", lambda: 10**11)
    with pytest.raises(ValueError, match="expired"):
        calls.exchange(
            "test", 1, greeted=True, channel="phone", speech="Yes", invitation=ref
        )
    with pytest.raises(ValueError, match="permission"):
        out.call_request("whatsapp", "12025550101", "a", "b")
    with pytest.raises(ValueError, match="country code"):
        out.call_request("phone", "12025550101", "a", "b")
    with pytest.raises(ValueError, match="extension"):
        agent_config("https://example.org", "test", ask_extension=True, outbound=True)


def test_hosted_outbound_checks_agent_before_reserving(monkeypatch):
    import httpx
    from edsl.coop import Coop
    from requests import Response
    from uuid import uuid4

    uid, respondent = str(uuid4()), str(uuid4())
    agent = agent_config("https://api.example.org", "workspace_secret", hosted=True)

    def get(url, **kw):
        return httpx.Response(200, request=httpx.Request("GET", url), json=agent)

    reserved = []

    def reserve(self, **kw):
        reserved.append(kw)
        result = Response()
        result.status_code = 200
        result._content = json.dumps({"invitation": "e" * 64}).encode()
        return result

    def send(url, headers, json, timeout):
        assert json["conversation_initiation_client_data"]["dynamic_variables"] == {
            "edsl_invitation": "e" * 64
        }
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={"success": True, "conversation_id": "conv_demo"},
        )

    monkeypatch.setattr(
        Coop,
        "__init__",
        lambda self: setattr(self, "api_url", "https://api.example.org"),
    )
    monkeypatch.setattr(Coop, "_send_server_request", reserve)
    monkeypatch.setattr(httpx, "get", get)
    monkeypatch.setattr(httpx, "post", send)
    monkeypatch.setenv("ELEVENLABS_API_KEY", "demo")
    args = [
        "humanize",
        "voice",
        "call",
        uid,
        "--to",
        "+12025550101",
        "--agent-id",
        "agent_demo",
        "--phone-number-id",
        "number_demo",
        "--respondent",
        respondent,
        "--confirm",
    ]
    runner = CliRunner()
    invalid = runner.invoke(app, args)
    assert invalid.exit_code != 0 and not reserved
    agent = agent_config(
        "https://api.example.org", "workspace_secret", hosted=True, outbound=True
    )
    result = runner.invoke(app, args)
    assert result.exit_code == 0, result.output
    assert reserved == [
        dict(
            uri=f"api/v0/human-surveys/{uid}/phone/invitations",
            method="POST",
            payload={"channel": "phone", "respondent_uuid": respondent},
        )
    ]
    assert "e" * 64 not in result.output


@pytest.mark.asyncio
async def test_web_link_and_voice_session(tmp_path, monkeypatch):
    import httpx
    from urllib.parse import urlsplit, parse_qs

    database = tmp_path / "web.db"
    calls = VoiceCalls(instrument(), database, extension="101")
    key = "fake-private-api-key"

    def get(url, headers, timeout, params=None):
        assert headers == {"xi-api-key": key}
        if params:
            assert url.endswith("conversation/get-signed-url")
            assert params == {
                "agent_id": "agent_demo",
                "include_conversation_id": "true",
            }
            data = {
                "signed_url": "wss://api.elevenlabs.io/v1/convai/conversation?signature=demo"
            }
        else:
            data = agent_config(
                "https://api.example.org", "workspace_secret", outbound=True
            )
        return httpx.Response(200, request=httpx.Request("GET", url), json=data)

    monkeypatch.setattr(httpx, "get", get)
    monkeypatch.setenv("ELEVENLABS_API_KEY", key)
    result = CliRunner().invoke(
        app,
        [
            "humanize",
            "voice",
            "web-link",
            "--database",
            str(database),
            "--agent-id",
            "agent_demo",
        ],
    )
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)["data"]
    url = urlsplit(data["url"])
    assert key not in result.output and url.path == "/v1/interview" and not url.query
    invite = parse_qs(url.fragment)["invite"][0]
    async with TestClient(TestServer(elevenlabs_app(calls, TOKEN))) as client:
        page = await client.get(url.path)
        assert page.status == 200 and page.headers["Cache-Control"] == "no-store"
        html = await page.text()
        assert "Start interview" in html and key not in html and invite not in html
        # Firefox needs the SDK's sample-rate converter. Only permit fetching
        # the pinned file, which the browser verifies before loading as a blob.
        converter = (
            "https://cdn.jsdelivr.net/npm/@alexanderolsen/"
            "libsamplerate-js@2.1.2/dist/libsamplerate.worklet.js"
        )
        policy = page.headers["Content-Security-Policy"].split(";")
        connect = next(p for p in policy if p.strip().startswith("connect-src "))
        assert converter in connect.split()
        assert "https://cdn.jsdelivr.net" not in connect.split()
        assert converter in html and 'integrity:"sha384-' in html
        assert "libsampleratePath" in html and "URL.revokeObjectURL" in html
        assert "Work from home" in await post(client, 1, "yes", invite=invite)
        assert "Why?" in await post(client, 2, "no", invite=invite)
        assert (
            "Thanks" in (await post(client, 3, "The commute.", invite=invite))["speech"]
        )
        assert (
            calls.results()[0].agent.traits["collection_interface"] == "browser_voice"
        )


def test_dedicated_recording_agent():
    args = ("https://example.org", "secret", "voice")
    for flags in ({}, {"hosted": True}, {"outbound": True}):
        with pytest.raises(ValueError):
            agent_config(*args, record_days=7, **flags)
    with pytest.raises(ValueError):
        agent_config(*args, hosted=True, outbound=True, record_days=365)
    for days in (7, 30, 90):
        profile = agent_config(*args, hosted=True, outbound=True, record_days=days)
        assert profile["platform_settings"]["privacy"] == {
            "record_voice": True,
            "retention_days": days,
            "delete_audio": True,
            "delete_transcript_and_pii": True,
            "apply_to_existing_conversations": False,
        }
        greeting = profile["conversation_config"]["agent"]["first_message"]
        assert "agree to be recorded" in greeting and f"{days} days" in greeting
