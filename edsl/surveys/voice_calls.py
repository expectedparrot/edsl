"""A single-survey webhook for incoming telephone and WhatsApp Business calls."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import sqlite3
import threading
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4
from xml.etree import ElementTree as ET

from . import voice_outbound as outbound
from .base import EndOfSurvey
from .exceptions import SurveyRuleCannotEvaluateError
from .voice import SPOKEN_TYPES, VoiceMark, _normalize, _plain, mark_voice, voice_prompt


def _now():
    return datetime.now(timezone.utc).isoformat()


def _response(text, action=None):
    root = ET.Element("Response")
    # Say before Gather so an early noise cannot truncate the choices.
    ET.SubElement(root, "Say", language="en-US").text = text
    if action:
        ET.SubElement(
            root,
            "Gather",
            input="speech",
            language="en-US",
            action=action,
            method="POST",
            timeout="6",
            speechTimeout="3",
            actionOnEmptyResult="true",
        )
    else:
        ET.SubElement(root, "Hangup")
    return ET.tostring(root, encoding="unicode")


@dataclass(frozen=True)
class VoiceReply:
    text: str
    status: str
    turn: int


def extension_digits(speech):
    """Parse keypad or spoken digits, preserving leading zeros."""
    command = _normalize(speech)
    digits = dict(
        zip(
            "zero one two three four five six seven eight nine".split(),
            "0123456789",
        )
    )
    digits["oh"] = "0"
    sequence = re.sub(r"^\[?dtmf(?: input)?\s*:?\s*", "", command)
    sequence = sequence.removesuffix("]").removesuffix("#")
    entered = "".join(digits.get(word, word) for word in re.split(r"[ ,\-]+", sequence))
    return entered if re.fullmatch(r"[0-9]{1,10}", entered) else None


class VoiceCalls:
    """Persist the current rendered question and process each call turn once."""

    def __init__(
        self, survey, database, *, max_clarifications=2, extension=None, validator=None
    ):
        self.validator = validator
        # Serialize retries for a given call without keeping a lock per caller.
        self._turn_locks = [threading.Lock() for _ in range(64)]
        if extension is not None and not re.fullmatch(r"[0-9]{1,10}", extension):
            raise ValueError("Use one to ten digits for the extension.")
        self.extension = extension
        if not survey.questions:
            raise ValueError("A call needs at least one question.")
        unsupported = [
            q.question_name
            for q in survey.questions
            if q.question_type not in SPOKEN_TYPES
        ]
        if unsupported:
            raise ValueError(
                "These questions cannot be administered by phone: "
                + ", ".join(unsupported)
            )
        if survey.scale_direction_randomization:
            raise ValueError(
                "Call surveys do not yet support scale direction randomization."
            )
        for q in survey.questions:
            missing = q.parameters.difference(survey.question_names)
            if missing:
                raise ValueError(
                    f"Resolve external fields before taking calls for {q.question_name}: "
                    + ", ".join(sorted(missing))
                )
        if type(max_clarifications) is not int or not 0 <= max_clarifications <= 5:
            raise ValueError("max_clarifications must be an integer from 0 to 5.")
        self.survey = survey
        self.max_clarifications = max_clarifications
        self.database = Path(database)
        if not self.database.exists():
            self.database.touch(mode=0o600, exist_ok=True)
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS instrument (id INTEGER PRIMARY KEY, survey TEXT)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS calls (id TEXT PRIMARY KEY, turn INTEGER, state TEXT, reply TEXT)"
            )
            spec = json.dumps(survey.to_dict(add_edsl_version=False), sort_keys=True)
            db.execute("INSERT OR IGNORE INTO instrument VALUES (1, ?)", (spec,))
            if (
                db.execute("SELECT survey FROM instrument WHERE id=1").fetchone()[0]
                != spec
            ):
                raise ValueError(
                    "This database belongs to a different survey revision."
                )

    def _advance(self, state, current, prefix):
        entries = state["entries"]
        answers = {f"{name}.answer": entry["answer"] for name, entry in entries.items()}
        plan = state["plan"]
        while True:
            item = self.survey.next_question_with_instructions(
                current, answers, order=plan["order"], unselected=plan["unselected"]
            )
            if item is EndOfSurvey:
                state["status"] = "completed"
                state.pop("question", None)
                return prefix + "Thanks for taking the survey. Goodbye!"
            if hasattr(item, "question_name"):
                break
            if getattr(item, "text", None):
                prefix += _plain(item.text) + " "
            current = item
        name = item.question_name
        if name in entries:
            raise ValueError("Voice calls require forward-only survey routing.")
        # Render once per visit. Never re-draw choices on clarification.
        size = getattr(item, "option_sample_size", None)
        if isinstance(getattr(item, "question_options", None), dict):
            from ..runner.service import JobService

            # Resolve the combined list before render tries to rebuild a
            # template descriptor with a list in its "from" field.
            data = item.to_dict(add_edsl_version=False)
            data["question_options"] = JobService._resolve_question_options(
                item.question_options,
                {key: entry["answer"] for key, entry in entries.items()},
                None,
                require_base=size is not None,
            )
            item = type(item).from_dict(data)
        rendered = item.render(
            {key: {"answer": value["answer"]} for key, value in entries.items()},
            max_nesting=1,
        )
        q = rendered.to_dict(add_edsl_version=False)
        if "question_options" in q:
            from .option_draw import draw_deferred_options, replay_option_draw

            options = q["question_options"]
            if size is not None:
                draw = draw_deferred_options([item], [], {name: size})[name]
                options = replay_option_draw(name, options, draw)
            elif name in self.survey.questions_to_randomize:
                from .option_draw import shuffle_pinned
                import random

                options = shuffle_pinned(options, self.survey.options_to_pin.get(name, []), random)
            q["question_options"] = options
        state.update(question=q, retries=0, prompt=voice_prompt(q), started=_now())
        return prefix + state["prompt"]

    def _turn(self, state, speech, confidence):
        q = state["question"]
        name = q["question_name"]
        command = _normalize(speech)
        if command in {"stop survey", "end survey"}:
            state["status"] = "stopped"
            return "Thanks for your time. Goodbye!"
        if command in {"repeat question", "repeat the question"}:
            return state["prompt"]
        mark = mark_voice(q, speech)
        evidence = {}
        if confidence is not None and confidence < 0.5:
            if mark.status == "answered":
                mark = VoiceMark("unclear")
        elif mark.status == "unclear" and self.validator is not None:
            validated = self.validator.validate(q, speech)
            if validated:
                mark, quote = validated
                evidence = {"validation_model": self.validator.model, "quote": quote}
        state["attempts"].append(
            dict(
                question=name,
                prompt=state["spoken"],
                transcript=speech,
                confidence=confidence,
                status=mark.status,
                at=_now(),
                **evidence,
            )
        )
        if mark.status in {"no_speech", "unclear"}:
            if state["retries"] < self.max_clarifications:
                state["retries"] += 1
                return "I didn't catch that. " + state["prompt"]
            # No guessed answers, and no endless loop if the caller goes silent.
            state["status"] = "incomplete"
            return "I couldn't record a clear answer, so I'll stop here. Thank you."
        state["entries"][name] = dict(
            answer=mark.answer,
            question_presented=True,
            question_options=q.get("question_options"),
            started_at=state["started"],
            answered_at=_now(),
            status=mark.status,
        )
        try:
            return self._advance(
                state,
                name,
                "" if mark.status == "answered" else "I'll leave that unanswered. ",
            )
        except SurveyRuleCannotEvaluateError:
            # A refused numerical gate cannot be compared with a cutoff.
            # Keep the refusal and never guess which route is eligible.
            state["status"] = "incomplete"
            return "I can't determine the next question. I'll stop here. Thank you."

    def respond(self, call_id, turn, *, channel, speech="", confidence=None):
        """Render a signed Twilio turn, including the next action URL."""
        reply = self.exchange(
            call_id, turn, channel=channel, speech=speech, confidence=confidence
        )
        action = f"/voice/{reply.turn + 1}" if reply.status == "active" else None
        return _response(reply.text, action)

    def exchange(
        self,
        call_id,
        turn,
        *,
        channel,
        speech="",
        confidence=None,
        greeted=False,
        invitation=None,
    ):
        """Commit one turn and return the next utterance independently of transport.

        Twilio starts at turn zero. An agent that already spoke a greeting supplies
        its own counter and the caller's response to that greeting. Never mark
        the greeting response as the answer to a question the caller hasn't heard.
        """
        conversation_hash = hashlib.sha256(call_id.encode()).hexdigest()
        key = (
            outbound.invitation_key(invitation)
            if invitation is not None
            else conversation_hash
        )
        lock = self._turn_locks[int(key[:2], 16) % len(self._turn_locks)]
        with lock, closing(sqlite3.connect(self.database)) as db, db:
            row = db.execute(
                "SELECT turn, state FROM calls WHERE id=?", (key,)
            ).fetchone()
            state = json.loads(row[1]) if row else {}
            if invitation is not None:
                if "invitation" not in state:
                    raise ValueError("Unknown invitation.")
                outbound.bind(state["invitation"], conversation_hash)
                channel = state["invitation"]["channel"]
            if row and row[0] >= 0:
                if turn <= row[0] or state["status"] != "active":
                    return VoiceReply(state["spoken"], state["status"], row[0])
                if turn != row[0] + 1:
                    raise ValueError("Unexpected call turn.")
            else:
                if not greeted and turn != 0:
                    raise ValueError("Unexpected call turn.")
                state.update(
                    response_uuid=str(uuid4()),
                    channel=channel,
                    status="active",
                    plan=self.survey.draw_question_plan(),
                    entries={},
                    attempts=[],
                )
            if "question" in state:
                text = self._turn(state, speech, confidence)
            elif invitation is not None:
                start = outbound.decision(speech)
                if start:
                    text = self._advance(state, None, "")
                elif (
                    start is False or state.get("retries", 0) >= self.max_clarifications
                ):
                    state["status"] = "stopped"
                    text = outbound.GOODBYE
                else:
                    state["retries"] = state.get("retries", 0) + 1
                    text = outbound.REPEAT
            elif greeted:
                text = self._start_after_greeting(state, speech)
            else:
                text = self._advance(
                    state,
                    None,
                    "This automated survey saves your transcribed answers. "
                    "After each question, speak your answer, or say repeat question, skip, or stop survey. ",
                )
            state["spoken"] = text
            # Model calls must not hold the database write lock. Recheck the
            # previous turn before committing in case another worker advanced.
            db.execute("BEGIN IMMEDIATE")
            current = db.execute(
                "SELECT turn, state FROM calls WHERE id=?", (key,)
            ).fetchone()
            if current != row:
                if current and current[0] >= turn:
                    saved = json.loads(current[1])
                    if invitation is not None:
                        outbound.bind(saved["invitation"], conversation_hash)
                    return VoiceReply(saved["spoken"], saved["status"], current[0])
                raise ValueError("Call changed during this turn.")
            db.execute(
                "INSERT OR REPLACE INTO calls VALUES (?, ?, ?, ?)",
                (key, turn, json.dumps(state), text),
            )
            return VoiceReply(text, state["status"], turn)

    def _start_after_greeting(self, state, speech):
        command = _normalize(speech)
        if self.extension is None and command in {
            "start",
            "start survey",
            "begin",
            "yes",
            "ready",
            "yes please",
        }:
            return self._advance(state, None, "")
        if command in {
            "no",
            "no thanks",
            "stop",
            "stop survey",
            "end survey",
            "decline",
        }:
            state["status"] = "stopped"
            return "Goodbye."
        if self.extension is not None:
            # A keypad sequence arrives as a user turn. Allow spoken digits too.
            entered = extension_digits(command)
            if entered == self.extension:
                return self._advance(state, None, "")
        retries = state.get("retries", 0)
        if retries >= self.max_clarifications:
            state["status"] = "incomplete"
            if self.extension is not None:
                return "I couldn't match that extension. Goodbye."
            return "I couldn't hear a clear start request. Goodbye."
        state["retries"] = retries + 1
        if self.extension is not None:
            return "Please enter your survey extension followed by pound, or say the digits."
        return "Say start to begin, or stop survey to end the call."

    def results(self, *, include_partial=False):
        """Return ordinary EDSL Results with decisions and transcripts in row metadata."""
        from ..results import Results

        rows, audits = [], []
        with closing(sqlite3.connect(self.database)) as db:
            for (data,) in db.execute(
                "SELECT state FROM calls WHERE turn >= 0 ORDER BY rowid"
            ):
                state = json.loads(data)
                if state["status"] != "completed" and not include_partial:
                    continue
                entries = state["entries"]
                presented = state.get("question", {}).get("question_name")
                entries = {
                    name: entries.get(name, {"question_presented": name == presented})
                    for name in self.survey.question_names
                }
                traits = {
                    "collection_interface": state["channel"],
                    "voice_status": state["status"],
                }
                if state.get("invitation", {}).get("respondent"):
                    traits["respondent_uuid"] = state["invitation"]["respondent"]
                rows.append(
                    dict(
                        response_uuid=state["response_uuid"],
                        response_json_string=json.dumps(entries),
                        agent_traits_json_string=json.dumps(traits),
                    )
                )
                audits.append(state["attempts"])
        results = Results.from_human_responses(self.survey, rows, decode_files=False)
        for result, attempts in zip(results, audits):
            result.metadata["voice_attempts"] = attempts
        return results


def validate_origin(public_url: str):
    url = urlsplit(public_url)
    if (
        url.scheme != "https"
        or not url.hostname
        or url.username
        or url.password
        or url.path not in ("", "/")
        or url.query
        or url.fragment
    ):
        raise ValueError(
            "Provide a public HTTPS origin without a path, query or credentials."
        )
    return public_url.rstrip("/")


def voice_app(calls: VoiceCalls, public_url: str, auth_token: str, *, speech=None):
    """Serve only signed Twilio Voice POSTs. The external origin is operator supplied."""
    from aiohttp import web
    from twilio.request_validator import RequestValidator

    public_url = validate_origin(public_url)
    if not auth_token:
        raise ValueError("Set TWILIO_AUTH_TOKEN in the server environment.")
    validator = RequestValidator(auth_token)

    async def handle(request):
        if (
            request.content_type != "application/x-www-form-urlencoded"
            or request.query_string
        ):
            raise web.HTTPBadRequest()
        fields = await request.post()
        signature = request.headers.get("X-Twilio-Signature", "")
        if not validator.validate(public_url + request.path, fields, signature):
            raise web.HTTPForbidden()
        if not fields.get("CallSid") or any(len(fields.getall(k)) != 1 for k in fields):
            raise web.HTTPBadRequest()
        try:
            confidence = (
                float(fields["Confidence"]) if fields.get("Confidence") else None
            )
            if confidence is not None and not 0 <= confidence <= 1:
                raise ValueError
            xml = await asyncio.to_thread(
                calls.respond,
                fields["CallSid"],
                int(request.match_info.get("turn", "0")),
                channel=(
                    "whatsapp"
                    if any(
                        fields.get(k, "").startswith("whatsapp:")
                        for k in ("From", "To")
                    )
                    else "phone"
                ),
                speech=fields.get("SpeechResult", ""),
                confidence=confidence,
            )
        except ValueError:
            raise web.HTTPBadRequest()
        if speech is not None:
            xml = await speech.play(xml, public_url)
        return web.Response(text=xml, content_type="application/xml")

    app = web.Application(client_max_size=64 * 1024)
    if speech is not None:
        app.router.add_get("/voice/audio/{token}.mp3", speech.media)
    app.router.add_post("/voice", handle)
    app.router.add_post(r"/voice/{turn:[1-9][0-9]*}", handle)
    return app
