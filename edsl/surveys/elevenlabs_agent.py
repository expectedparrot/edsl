"""ElevenAgents custom Chat Completions transport for an EDSL voice survey."""

from __future__ import annotations

import asyncio
import hmac
import json
import re
import time
from uuid import uuid4

from aiohttp import web

from . import voice_outbound as outbound_calls
from .voice_calls import VoiceCalls, VoiceReply, validate_origin


MODEL = "edsl-voice-survey"
API_BASE = "/v1"
HOSTED_BASE = "/api/v0/humanize-voice/v1"
ENDPOINT = API_BASE + "/chat/completions"
CONVERSATION = "X-EDSL-Conversation"
TURN = "X-EDSL-Turn"
CHANNEL = "X-EDSL-Channel"
GREETING = (
    "This is an automated survey. We save your transcribed answers. "
    "You can say repeat question, skip, or stop survey at any time. "
    "Say start to begin."
)
EXTENSION_GREETING = (
    "Welcome to the automated survey line. We save your transcribed answers. "
    "You can say stop survey at any time. "
    "Please enter your extension followed by pound, or say the digits."
)


def agent_config(
    public_url: str,
    secret_id: str,
    voice_id: str | None = None,
    *,
    ask_extension=False,
    hosted=False,
    outbound=False,
    record_days=0,
) -> dict:
    """Build a Create Agent request. The secret reference is never the token itself."""
    if outbound and ask_extension:
        raise ValueError(
            "Outbound calls already select a survey. Omit --ask-extension."
        )
    if record_days and not (
        hosted and outbound and voice_id and record_days in (7, 30, 90)
    ):
        raise ValueError(
            "Recording requires --hosted --outbound --voice-id and a retention period of 7, 30 or 90 days."
        )
    ask_extension = (ask_extension or hosted) and not outbound
    if not secret_id.strip():
        raise ValueError("Provide the ID of the ElevenLabs workspace secret.")
    custom = {
        # ElevenAgents appends /chat/completions when it sends each turn.
        "url": validate_origin(public_url) + (HOSTED_BASE if hosted else API_BASE),
        "model_id": MODEL,
        "api_type": "chat_completions",
        "api_key": {"secret_id": secret_id},
        "request_headers": {
            CONVERSATION: {"variable_name": "system__conversation_id"},
            TURN: {"variable_name": "system__agent_turns"},
            CHANNEL: {"variable_name": "system__channel"},
        },
    }
    if outbound:
        custom["url"] += "/outbound"
        custom["request_headers"][outbound_calls.HEADER] = {
            "variable_name": outbound_calls.VARIABLE
        }
    prompt = {
        "llm": "custom-llm",
        "custom_llm": custom,
        "prompt": "Read each EDSL survey utterance exactly as supplied.",
        "backup_llm_config": {"preference": "disabled"},
        "built_in_tools": {
            "end_call": {
                "type": "system",
                "name": "end_call",
                "params": {"system_tool_type": "end_call"},
            }
        },
    }
    conversation = {
        "agent": {
            "language": "en",
            "first_message": (
                outbound_calls.GREETING
                if outbound
                else (EXTENSION_GREETING if ask_extension else GREETING)
            ),
            "disable_first_message_interruptions": True,
            "prompt": prompt,
        },
        # The endpoint commits answers. Never send it a speculative transcript.
        "turn": {
            "speculative_turn": False,
            "turn_timeout": 10,
            "silence_end_call_timeout": 60,
        },
    }
    if voice_id:
        conversation["tts"] = {"voice_id": voice_id}
    if ask_extension:
        conversation["conversation"] = {
            "dtmf_input_settings": {
                "dtmf_input_timeout": 3,
                "hash_terminator": True,
                "redact_input": True,
            }
        }
    privacy = {"record_voice": False}
    if record_days:
        privacy = dict(
            record_voice=True,
            retention_days=record_days,
            delete_audio=True,
            delete_transcript_and_pii=True,
            apply_to_existing_conversations=False,
        )
        conversation["agent"]["first_message"] = (
            "Hi, I'm an automated survey interviewer. This interview is being recorded. "
            f"The survey creator can listen for {record_days} days. We save your transcribed answers. "
            "You can say stop survey at any time. Do you agree to be recorded and begin? Please say yes or no."
        )
    return {
        "name": (
            f"EDSL Recorded Survey ({record_days} days)"
            if record_days
            else "EDSL Outbound Survey" if outbound else "EDSL Voice Survey"
        ),
        "conversation_config": conversation,
        "platform_settings": {
            "auth": {"enable_auth": True},
            "privacy": privacy,
        },
    }


def _latest_speech(messages):
    """Read only the final user message. Never reuse a prior answer on timeout."""
    if (
        not isinstance(messages, list)
        or not messages
        or not isinstance(messages[-1], dict)
    ):
        raise ValueError("Missing turn messages.")
    message = messages[-1]
    if message.get("role") == "assistant":
        # A re-engagement after silence can end with the previous agent turn.
        return ""
    if message.get("role") != "user":
        raise ValueError("Expected the respondent's reply.")
    content = message.get("content")
    if isinstance(content, list) and all(
        isinstance(part, dict)
        and part.get("type") == "text"
        and isinstance(part.get("text"), str)
        for part in content
    ):
        content = " ".join(part["text"] for part in content)
    if not isinstance(content, str):
        raise ValueError("Expected a text transcript.")
    if content.strip().lower() in {"(silence)", "<silence>"}:
        return ""
    return content


def _collection_interface(source):
    if source in {
        "twilio",
        "sip_trunk",
        "exotel",
        "genesys",
        "avaya",
        "audiocodes",
        "phone",
    }:
        return "phone"
    if source == "whatsapp":
        return "whatsapp"
    if source in {"widget", "js_sdk", "react_sdk", "browser", "web"}:
        return "browser"
    return "elevenlabs"


def speech_events(reply: VoiceReply, can_end: bool) -> str:
    """Queue speech before end_call so the caller hears the farewell."""
    identifier = uuid4().hex
    base = {
        "id": "chatcmpl-" + identifier,
        "object": "chat.completion.chunk",
        "created": int(time.time()),
        "model": MODEL,
    }

    def chunk(delta, finish=None):
        choice = {"index": 0, "delta": delta, "finish_reason": finish}
        return "data: " + json.dumps({**base, "choices": [choice]}) + "\n\n"

    body = chunk({"role": "assistant", "content": reply.text})
    if reply.status != "active" and can_end:
        # A tool-only response can disconnect before any audio is generated.
        # Put the farewell in the normal speech stream exactly once.
        arguments = {"reason": "Survey " + reply.status}
        tool = {
            "index": 0,
            "id": "call_" + identifier,
            "type": "function",
            "function": {"name": "end_call", "arguments": json.dumps(arguments)},
        }
        body += chunk({"tool_calls": [tool]}) + chunk({}, "tool_calls")
    else:
        body += chunk({}, "stop")
    return body + "data: [DONE]\n\n"


def validate_voice_token(token: str) -> None:
    if not token or not token.isascii() or any(c.isspace() for c in token):
        raise ValueError(
            "Set EDSL_VOICE_TOKEN to a private bearer token without whitespace."
        )


def parse_turn(headers, data):
    """Read one authenticated chat completion request from either web framework."""
    conversation = headers.get(CONVERSATION, "")
    turn = headers.get(TURN, "")
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,200}", conversation) or not re.fullmatch(
        r"[0-9]{1,9}", turn
    ):
        raise ValueError("Check the conversation and turn variable headers.")
    if not isinstance(data, dict) or data.get("model") != MODEL:
        raise ValueError("Expected model " + MODEL)
    speech = _latest_speech(data.get("messages"))
    tools = data.get("tools") or []
    if not isinstance(tools, list):
        raise ValueError("Expected a list of tools.")
    can_end = any(
        isinstance(t, dict)
        and t.get("type") == "function"
        and isinstance(t.get("function"), dict)
        and t["function"].get("name") == "end_call"
        for t in tools
    )
    return conversation, int(turn), speech, can_end


def elevenlabs_app(calls: VoiceCalls, token: str) -> web.Application:
    """Serve a single survey. The agent authenticates with its custom LLM API key."""
    validate_voice_token(token)
    expected = ("Bearer " + token).encode()

    async def handle(request):
        if not hmac.compare_digest(
            request.headers.get("Authorization", "").encode(), expected
        ):
            raise web.HTTPUnauthorized(headers={"WWW-Authenticate": "Bearer"})
        if request.content_type != "application/json":
            raise web.HTTPUnsupportedMediaType()
        try:
            data = await request.json()
        except (ValueError, UnicodeError):
            raise web.HTTPBadRequest(text="Invalid JSON.") from None
        try:
            conversation, turn, speech, can_end = parse_turn(request.headers, data)
        except ValueError as exc:
            raise web.HTTPBadRequest(text=str(exc)) from None
        try:
            reply = await asyncio.to_thread(
                calls.exchange,
                "elevenlabs:" + conversation,
                turn,
                speech=speech,
                greeted=True,
                invitation=(
                    request.headers.get(outbound_calls.HEADER, "")
                    if request.path == API_BASE + "/outbound/chat/completions"
                    else None
                ),
                channel=_collection_interface(request.headers.get(CHANNEL, "")),
            )
        except ValueError:
            raise web.HTTPConflict(text="Cannot advance this survey turn.") from None
        return web.Response(
            text=speech_events(reply, can_end),
            content_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )

    app = web.Application(client_max_size=2 * 1024 * 1024)

    async def interview(request):
        html = outbound_calls.interview_page()
        return web.Response(
            text=html,
            content_type="text/html",
            headers=outbound_calls.interview_headers(html),
        )

    app.router.add_get(API_BASE + "/interview", interview, allow_head=False)
    app.router.add_post(ENDPOINT, handle)
    app.router.add_post(API_BASE + "/outbound/chat/completions", handle)
    return app
