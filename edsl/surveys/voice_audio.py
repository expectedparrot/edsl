"""Optional ElevenLabs speech for phone and WhatsApp calls."""

import asyncio
from collections import OrderedDict
import hashlib
import logging
import re
import secrets
import time
from xml.etree import ElementTree as ET

import httpx
from aiohttp import web


class ElevenLabsSpeech:
    """Serve generated prompts via short-lived, opaque media URLs.

    Only a signed call can request synthesis. A media fetch can only read a
    previously generated MP3. The API key and question text never go in a URL.
    """

    def __init__(self, voice_id, api_key):
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", voice_id):
            raise ValueError("Use an ElevenLabs voice ID.")
        if not api_key:
            raise ValueError("Set ELEVENLABS_API_KEY in the server environment.")
        self._voice_id = voice_id
        self._key = api_key
        self._prompts = OrderedDict()
        self._media = {}

    async def _generate(self, text):
        async with httpx.AsyncClient() as client:
            response = await client.post(
                f"https://api.elevenlabs.io/v1/text-to-speech/{self._voice_id}",
                params={"output_format": "mp3_44100_128"},
                headers={"xi-api-key": self._key},
                json={"text": text, "model_id": "eleven_multilingual_v2"},
            )
            response.raise_for_status()
            if (
                not response.headers.get("content-type", "").startswith("audio/")
                or not response.content
            ):
                raise ValueError("Expected an audio response.")
            return response.content

    async def play(self, xml, origin):
        root = ET.fromstring(xml)
        say = root.find("Say")
        digest = hashlib.sha256(say.text.encode()).digest()
        entry = self._prompts.get(digest)
        if entry is None or entry[0] <= time.monotonic() + 30:
            try:
                audio = await asyncio.wait_for(self._generate(say.text), timeout=6)
            except (httpx.HTTPError, asyncio.TimeoutError, ValueError):
                logging.getLogger(__name__).warning(
                    "ElevenLabs unavailable. Using Twilio speech."
                )
                return xml
            # Another call may have filled this entry during synthesis.
            entry = self._prompts.get(digest)
            if entry is None or entry[0] <= time.monotonic() + 30:
                if entry:
                    self._media.pop(entry[1], None)
                token = secrets.token_urlsafe(32)
                entry = self._prompts[digest] = (time.monotonic() + 600, token)
                self._media[token] = (entry[0], audio)
                if len(self._prompts) > 128:
                    _, (_, oldest) = self._prompts.popitem(last=False)
                    self._media.pop(oldest, None)
        self._prompts.move_to_end(digest)
        say.clear()
        say.tag = "Play"
        say.text = f"{origin}/voice/audio/{entry[1]}.mp3"
        return ET.tostring(root, encoding="unicode")

    async def media(self, request):
        entry = self._media.get(request.match_info["token"])
        if not entry or entry[0] <= time.monotonic():
            raise web.HTTPNotFound()
        return web.Response(
            body=entry[1],
            content_type="audio/mpeg",
            headers={"Cache-Control": "private, no-store"},
        )
