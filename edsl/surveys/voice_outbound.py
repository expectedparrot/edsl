"""One-use survey invitations for outbound ElevenLabs voice calls."""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from uuid import UUID

from .voice import _normalize

HEADER = "X-EDSL-Invitation"
VARIABLE = "edsl_invitation"
GREETING = (
    "Hi, I'm an automated survey interviewer. We save your transcribed answers. "
    "You can say stop survey at any time. Is now a good time to begin?"
)
REPEAT = "Would you like to begin the survey? Please say yes or no."
GOODBYE = "Thanks for your time. Goodbye!"


def decision(speech):
    command = _normalize(speech)
    if command in {
        "yes",
        "yes please",
        "yeah",
        "yep",
        "sure",
        "ok",
        "okay",
        "start",
        "start survey",
        "begin",
        "ready",
        "go ahead",
        "yes it is",
    }:
        return True
    if command in {
        "no",
        "nope",
        "no thanks",
        "no thank you",
        "not now",
        "decline",
        "stop",
        "stop survey",
        "end survey",
        "no it isn't",
        "no it is not",
    }:
        return False
    return None


def invitation_key(reference):
    if not isinstance(reference, str) or not re.fullmatch(r"[a-f0-9]{64}", reference):
        raise ValueError("Invalid invitation.")
    return hashlib.sha256(("outbound:" + reference).encode()).hexdigest()


def new_invitation(channel, respondent_uuid=None):
    if channel not in {"phone", "whatsapp", "browser_voice"}:
        raise ValueError("Unsupported channel.")
    # WhatsApp may first wait for approval of the permission template.
    ttl = 86400 if channel == "whatsapp" else 900
    return secrets.token_hex(32), {
        "channel": channel,
        "respondent": str(UUID(str(respondent_uuid))) if respondent_uuid else None,
        "expires": int(time.time()) + ttl,
    }


def bind(invite, conversation_hash):
    """Call under a database lock. Every subsequent request must match."""
    if "conversation" not in invite:
        if invite["expires"] <= time.time():
            raise ValueError("Invitation expired.")
        invite["conversation"] = conversation_hash
    if invite["conversation"] != conversation_hash:
        raise ValueError("Invitation already used.")


def reserve_local(database, channel, respondent_uuid=None):
    reference, invite = new_invitation(channel, respondent_uuid)
    with closing(
        sqlite3.connect(Path(database).resolve().as_uri() + "?mode=rw", uri=True)
    ) as db, db:
        if not db.execute("SELECT 1 FROM instrument WHERE id=1").fetchone():
            raise ValueError("Start this survey's voice server first.")
        db.execute(
            "INSERT INTO calls (id, turn, state, reply) VALUES (?, -1, ?, '')",
            (invitation_key(reference), json.dumps({"invitation": invite})),
        )
    return reference


def call_request(
    channel, destination, agent_id, number_id, template=None, language=None
):
    """Build a provider request without any survey, transcript or respondent data."""
    if not all(re.fullmatch(r"[A-Za-z0-9_-]+", v or "") for v in (agent_id, number_id)):
        raise ValueError("Supply the outbound agent ID and source phone number ID.")
    if channel == "phone":
        if template or language:
            raise ValueError("Permission templates apply only to WhatsApp.")
        if not re.fullmatch(r"\+[1-9][0-9]{6,14}", destination):
            raise ValueError("Use a phone number including + and country code.")
        return "twilio/outbound-call", dict(
            agent_id=agent_id,
            agent_phone_number_id=number_id,
            to_number=destination,
            call_recording_enabled=False,
        )
    if channel != "whatsapp" or not re.fullmatch(r"[0-9]+", destination):
        raise ValueError("Use the numeric WhatsApp user ID without a plus sign.")
    if not template or not language:
        raise ValueError(
            "WhatsApp requires an approved call permission template and language."
        )
    return "whatsapp/outbound-call", dict(
        agent_id=agent_id,
        whatsapp_phone_number_id=number_id,
        whatsapp_user_id=destination,
        whatsapp_call_permission_request_template_name=template,
        whatsapp_call_permission_request_template_language_code=language,
    )


def interview_page():
    """Serve the same static page on the pilot and Humanize API origins."""
    return (Path(__file__).with_name("assets") / "voice_interview.html").read_text(
        encoding="utf-8"
    )


def interview_headers(html):
    """Grant microphone and WebSocket access only to the standalone interview."""
    import base64

    script = html.split("<script>", 1)[1].split("</script>", 1)[0]
    digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
    return {
        "Cache-Control": "no-store",
        "X-Frame-Options": "DENY",
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
        "Permissions-Policy": "microphone=(self), camera=(), geolocation=(), payment=(), usb=()",
        "Content-Security-Policy": (
            "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'; "
            f"script-src 'sha256-{digest}' 'wasm-unsafe-eval' blob: https://cdn.jsdelivr.net/npm/@elevenlabs/client@1.44.0/dist/lib.iife.js; "
            "connect-src 'self' wss://*.elevenlabs.io "
            "https://cdn.jsdelivr.net/npm/@alexanderolsen/libsamplerate-js@2.1.2/dist/libsamplerate.worklet.js; "
            "style-src 'unsafe-inline'; media-src blob:; worker-src blob:"
        ),
    }
