"""Voice survey tests run without accounts, audio devices or paid API calls."""

import asyncio
import json
from xml.etree import ElementTree as ET

import pytest
from click.testing import CliRunner

from edsl import (
    QuestionCheckBox,
    QuestionFreeText,
    QuestionLinearScale,
    QuestionMultipleChoice,
    QuestionNumerical,
    QuestionYesNo,
    Results,
    Survey,
)
from edsl.__main__ import app
from edsl.coop.coop_humanize_schema import HumanizeSchema, validate_humanize_schema
from edsl.coop.exceptions import HumanizeSchemaValidationError
from edsl.surveys.voice import voice_prompt, mark_voice, VoiceMark
from edsl.surveys.voice_calls import VoiceCalls, voice_app


def survey():
    s = Survey(
        [
            QuestionYesNo(question_name="attended", question_text="Did you attend?"),
            QuestionNumerical(
                question_name="hours",
                question_text="How many hours?",
                min_value=0,
                max_value=8,
            ),
            QuestionFreeText(
                question_name="feedback",
                question_text="You answered {{ attended.answer }}. Comments?",
            ),
        ]
    )
    s.add_rule("attended", "{{ attended.answer }} == 'No'", "feedback")
    return s


@pytest.mark.parametrize(
    "speech,expected",
    [
        ("two and a half.", 2.5),
        ("two point five", 2.5),
        ("-1", None),
        ("9", None),
        ("0", 0),
        ("2 or 3", None),
        ("two, sometimes three", None),
        ("two weeks", None),
        ("2.75", 2.75),
        ("twenty-two", None),
        ("one hundred", None),
    ],
)
def test_whole_number_expression(speech, expected):
    q = survey().get("hours").to_dict()
    mark = mark_voice(q, speech)
    assert mark == VoiceMark("unclear" if expected is None else "answered", expected)
    assert "from 0 to 8" in voice_prompt(q)


def test_choice_and_checkbox():
    q = QuestionMultipleChoice(
        question_name="drink",
        question_text="Drink?",
        question_options=["Tea", "Coffee", "Don't know"],
    ).to_dict()
    assert mark_voice(q, "Oh, definitely a coffee person.").answer == "Coffee"
    assert mark_voice(q, "Coffee or tea").status == "unclear"
    assert mark_voice(q, "not coffee").status == "unclear"
    assert mark_voice(q, "Don't know").answer == "Don't know"
    assert "Coffee" not in voice_prompt(q, read_options=False)
    assert voice_prompt(q).index("Tea") < voice_prompt(q).index("Coffee")
    q = QuestionCheckBox(
        question_name="drinks",
        question_text="Which drinks?",
        question_options=["Tea", "Coffee", "Milk", "None"],
        min_selections=2,
        max_selections=2,
    ).to_dict()
    assert mark_voice(q, "Coffee and tea.").answer == ["Tea", "Coffee"]
    for speech in (
        "Tea",
        "tea, tea",
        "Coffee and water",
        "Tea, milk, and coffee",
        "None and tea",
    ):
        assert mark_voice(q, speech, exclusive_options=["None"]).status == "unclear"
    assert mark_voice(q, "None", exclusive_options=["None"]).answer == ["None"]


def test_scale():
    q = QuestionLinearScale(
        question_name="rating",
        question_text="Rate it.",
        question_options=[1, 2, 3, 4, 5],
        option_labels={1: "Terrible", 5: "Great"},
    ).to_dict()
    for data in [q, json.loads(json.dumps(q))]:
        assert voice_prompt(data) == "Rate it. 1 to 5. 1 means Terrible. 5 means Great."
        assert voice_prompt(data, read_options=False) == "Rate it. Choose one."
        assert mark_voice(data, "Great.").answer == 5
        assert mark_voice(data, "four").answer == 4
        assert mark_voice(data, "six").status == "unclear"
        assert mark_voice(data, "Uh, uh, five. Gr- great.").answer == 5
        assert mark_voice(data, "1, terrible").answer == 1
        assert mark_voice(data, "Five, terrible").status == "unclear"
        assert mark_voice(data, "Five. T- great.").status == "unclear"
        assert mark_voice(data, "One or five, great").status == "unclear"


def test_persist_resume_retry_and_export(tmp_path):
    s = survey()
    db = tmp_path / "calls.db"
    calls = VoiceCalls(s, db)

    def send(i, speech="", **kwargs):
        return calls.respond("one", i, speech=speech, channel="whatsapp", **kwargs)

    assert "Did you attend?" in send(0)
    assert "hours" in send(1, "yes")
    calls = VoiceCalls(s, db)
    assert "hours" in send(2, "Two or three")
    low = send(3, "two", confidence=0.1)
    assert "hours" in low
    assert send(3, "eight") == low
    assert "You answered Yes." in send(4, "two and a half")
    assert "Hangup" in send(5, "Nice & short.")
    assert "Hangup" in send(5, "duplicate")
    assert len(calls.results()) == 1
    sp = tmp_path / "survey.json"
    sp.write_text(json.dumps(s.to_dict()))
    dest = tmp_path / "results.ep"
    run = CliRunner().invoke(
        app,
        [
            "humanize",
            "voice",
            "results",
            "--survey",
            str(sp),
            "--database",
            str(db),
            "-o",
            str(dest),
        ],
    )
    assert run.exit_code == 0, run.output
    assert json.loads(run.output)["data"]["count"] == 1
    row = Results.git.load(dest, sync_coop=False)[0]
    assert row.answer == {"attended": "Yes", "hours": 2.5, "feedback": "Nice & short."}
    assert row.agent.traits["collection_interface"] == "whatsapp"
    assert [a["status"] for a in row.metadata["voice_attempts"]] == [
        "answered",
        "unclear",
        "unclear",
        "answered",
        "answered",
    ]


def test_skip_repeat_refusal_silence_stop(tmp_path):
    calls = VoiceCalls(survey(), tmp_path / "calls.sqlite", max_clarifications=1)

    def send(key, turn, speech=""):
        return calls.respond(key, turn, channel="phone", speech=speech)

    for key in "abc":
        send(key, 0)
    assert "attend" in send("a", 1, "Repeat question.")
    assert "You answered No" in send("a", 2, "no")
    assert "Hangup" in send("a", 3, "I prefer not to answer.")
    assert "catch" in send("b", 1)
    assert "Hangup" in send("b", 2)
    assert "Hangup" in send("c", 1, "Stop survey")
    rows = calls.results()
    assert len(rows) == 1
    assert rows[0].answer["feedback"] is None
    assert rows[0].metadata["voice_attempts"][-1]["status"] == "refused"
    assert {
        r.agent.traits["voice_status"] for r in calls.results(include_partial=True)
    } == {"completed", "incomplete", "stopped"}
    with pytest.raises(ValueError, match="different survey"):
        VoiceCalls(Survey([QuestionFreeText.example()]), tmp_path / "calls.sqlite")


def test_signed_voice_webhook(tmp_path):
    validator = pytest.importorskip("twilio.request_validator").RequestValidator(
        "dummy"
    )
    from aiohttp.test_utils import TestClient, TestServer

    calls = VoiceCalls(survey(), tmp_path / "test.db")
    origin = "https://calls.example.org"

    async def exercise():
        async with TestClient(TestServer(voice_app(calls, origin, "dummy"))) as client:

            async def post(path, fields):
                signature = validator.compute_signature(origin + path, fields)
                return await client.post(
                    path, data=fields, headers={"X-Twilio-Signature": signature}
                )

            for source in ["+123", "whatsapp:+123"]:
                fields = {"CallSid": "CA" + source, "From": source}
                assert (await client.post("/voice", data=fields)).status == 403
                start = await post("/voice", fields)
                assert start.status == 200
                action = ET.fromstring(await start.text()).find("Gather").get("action")
                assert action == "/voice/1"
                assert (await post("/voice/2", fields)).status == 400
                reply = await post(
                    action, {**fields, "SpeechResult": "No.", "Confidence": "0.92"}
                )
                assert "You answered No" in await reply.text()
                end = await post("/voice/2", {**fields, "SpeechResult": "Great!"})
                assert ET.fromstring(await end.text()).find("Hangup") is not None

    asyncio.run(exercise())
    assert {r.agent.traits["collection_interface"] for r in calls.results()} == {
        "phone",
        "whatsapp",
    }


def test_voice_schema_and_cli(tmp_path):
    s = survey()
    sp = tmp_path / "survey.json"
    sp.write_text(json.dumps(s.to_dict()))
    runner = CliRunner()
    args = ["humanize", "schema", "create", "--survey", str(sp)]
    path = tmp_path / "config.json"
    run = runner.invoke(
        app,
        [
            *args,
            "--voice",
            "--no-read-options",
            "--max-clarifications",
            "1",
            "-o",
            str(path),
        ],
    )
    assert run.exit_code == 0, run.output
    assert json.loads(run.output)["status"] == "ok"
    cfg = HumanizeSchema.model_validate_json(path.read_text()).survey.voice
    assert cfg.enabled and not cfg.read_options and cfg.max_clarifications == 1
    off = runner.invoke(app, [*args, "--base-schema", str(path), "--no-voice"])
    assert (
        json.loads(off.output)["data"]["schema"]["survey"]["voice"]["enabled"] is False
    )
    for bad in [{"max_clarifications": 6}, {"enabled": "yes"}, {"probe": True}]:
        with pytest.raises(HumanizeSchemaValidationError):
            validate_humanize_schema(s, {"survey": {"voice": bad}})
    replies = tmp_path / "replies.json"
    replies.write_text(json.dumps(["yes", "two or three", "2.5", "Very nice."]))
    run = runner.invoke(
        app,
        [
            "humanize",
            "voice",
            "rehearse",
            "--survey",
            str(sp),
            "--responses",
            str(replies),
        ],
    )
    assert run.exit_code == 0, run.output
    data = json.loads(run.output)["data"]
    assert data["call_status"] == "completed"
    assert data["answers"]["hours"] == 2.5


def test_elevenlabs_audio_cache_and_fallback(tmp_path, monkeypatch):
    import httpx
    from aiohttp.test_utils import TestClient, TestServer
    from edsl.surveys.voice_audio import ElevenLabsSpeech

    validator = pytest.importorskip("twilio.request_validator").RequestValidator(
        "dummy"
    )
    origin = "https://calls.example.org"
    calls = VoiceCalls(survey(), tmp_path / "provider.db")
    voice = ElevenLabsSpeech("test_voice", "private-tts-key")
    requests = []

    async def post(self, url, **kwargs):
        assert url.endswith("/text-to-speech/test_voice")
        assert kwargs["headers"]["xi-api-key"] == "private-tts-key"
        assert set(kwargs["json"]) == {"model_id", "text"}
        requests.append(kwargs["json"]["text"])
        if len(requests) > 1:
            raise httpx.ReadTimeout("outage")
        return httpx.Response(
            200,
            content=b"mp3 bytes",
            headers={"Content-Type": "audio/mpeg"},
            request=httpx.Request("POST", url),
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", post)

    async def exercise():
        async with TestClient(
            TestServer(voice_app(calls, origin, "dummy", speech=voice))
        ) as client:

            async def turn(path, fields):
                signature = validator.compute_signature(origin + path, fields)
                response = await client.post(
                    path, data=fields, headers={"X-Twilio-Signature": signature}
                )
                assert response.status == 200
                xml = await response.text()
                assert "private-tts-key" not in xml
                return ET.fromstring(xml)

            assert (await client.get("/voice/audio/unknown.mp3")).status == 404
            assert not requests
            start = await turn("/voice", {"CallSid": "one"})
            again = await turn("/voice", {"CallSid": "two"})
            url = start.findtext("Play")
            assert url.startswith(origin + "/voice/audio/")
            assert again.findtext("Play") == url
            assert len(requests) == 1
            audio = await client.get(url.removeprefix(origin))
            assert audio.content_type == "audio/mpeg"
            assert await audio.read() == b"mp3 bytes"
            fallback = await turn("/voice/1", {"CallSid": "one", "SpeechResult": "yes"})
            assert "hours" in fallback.findtext("Say")
            assert "Did you attend" not in requests[1]
            assert fallback.find("Gather").get("action") == "/voice/2"

    asyncio.run(exercise())


def test_refusal_cannot_select_a_route_by_guessing(tmp_path):
    s = survey()
    s.add_stop_rule("hours", "{{ hours.answer }} < 3")
    calls = VoiceCalls(s, tmp_path / "test.db")
    for i, text in enumerate(["", "yes", "I don't know"]):
        xml = calls.respond("abc", i, channel="phone", speech=text)
    assert "Hangup" in xml
    assert (
        calls.results(include_partial=True)[0].agent.traits["voice_status"]
        == "incomplete"
    )


def test_unsupported_inputs_fail_before_call(tmp_path):
    q = QuestionFreeText(
        question_name="test", question_text="How was {{ scenario.place }}?"
    )
    with pytest.raises(ValueError, match="external fields"):
        VoiceCalls(Survey([q]), tmp_path / "calls.db")


def test_compound_checkbox_labels():
    q = {"question_type": "checkbox", "question_options": ["Salt and pepper", "Sugar"]}
    phrase = "Salt and pepper and sugar"
    assert mark_voice(q, phrase).answer == q["question_options"]
    q["question_options"].extend(["Salt", "Pepper"])
    assert mark_voice(q, phrase).status == "unclear"


def test_voice_draw_resolves_combined_options_once(tmp_path):
    survey = Survey([
        QuestionCheckBox(question_name="drinks", question_text="Which?",
                         question_options=["Tea", "Coffee", "Water"]),
        QuestionMultipleChoice(question_name="best", question_text="Best?",
                               question_options={"from": "{{ drinks.answer }}", "add": ["Other"]},
                               option_sample_size=2),
    ])
    calls = VoiceCalls(survey, tmp_path / "calls.db")
    calls.exchange("one", 0, channel="phone", speech="")
    prompt = calls.exchange("one", 1, channel="phone", speech="tea and coffee").text
    shown = [s for s in ("Tea", "Coffee", "Other") if s in prompt]
    assert "Water" not in prompt and len(shown) == 2
    assert calls.exchange("one", 2, channel="phone", speech="repeat question").text == prompt
    assert calls.exchange("one", 3, channel="phone", speech=shown[0]).status == "completed"
