"""Single-turn Coopr transcript extraction. No external service calls."""

import json
from types import SimpleNamespace

import httpx
import pytest

from edsl import QuestionFreeText, QuestionNumerical, Survey
from edsl.surveys.voice_calls import VoiceCalls
from edsl.surveys.voice_validation import TranscriptValidator


@pytest.fixture
def validator(monkeypatch):
    coop = SimpleNamespace(
        has_api_key=True,
        api_url="https://example.org",
        headers={"Authorization": "test"},
    )
    return TranscriptValidator(coop)


def test_extract_current_reply_only(tmp_path, validator, monkeypatch):
    survey = Survey(
        [
            QuestionFreeText(question_name="name", question_text="Preferred name?"),
            QuestionNumerical(
                question_name="hours",
                question_text="How many hours?",
                min_value=0,
                max_value=8,
            ),
        ]
    )
    calls = VoiceCalls(survey, tmp_path / "data.sqlite", validator=validator)
    requests = []

    def send(url, *, headers, json: dict, timeout):
        assert url == "https://example.org/execute"
        assert headers == {"Authorization": "test"}
        requests.append(json)
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={
                "success": True,
                "response": {
                    "stop_reason": "end_turn",
                    "content": [{"type": "text", "text": '{"quote":"three"}'}],
                },
            },
        )

    monkeypatch.setattr(httpx, "post", send)

    def turn(i, speech):
        return calls.exchange("phone", i, channel="phone", speech=speech)

    turn(0, "")
    turn(1, "Test Person")
    turn(2, "repeat question")
    turn(3, "two or three")
    assert not requests
    text = "I worked three hours."
    reply = turn(4, text)
    assert reply.status == "completed"
    assert turn(4, text) == reply
    (payload,) = requests
    assert payload["model"] == "claude-haiku-4-5-20251001"
    assert payload["inference_service"] == "anthropic"
    assert payload["fresh"] is True
    assert "cache_key" not in payload
    assert "Test Person" not in json.dumps(payload)
    assert json.loads(payload["messages"][1]["content"])["transcript"] == text
    row = calls.results()[0]
    assert row.answer["hours"] == 3
    last = row.metadata["voice_attempts"][-1]
    assert last["quote"] == "three" and last["transcript"] == text
    assert last["validation_model"] == "claude-haiku-4-5-20251001"


@pytest.mark.parametrize(
    "speech,quote",
    [
        ("I worked three hours.", "five"),
        ("I worked nine hours.", "nine"),
        ("I worked 23 hours.", "2"),
        ("I worked three hours.", "three hours"),
        ("I worked three hours.", None),
        ("two or three", "two"),
        ("not three", "three"),
    ],
)
def test_reject_invalid_or_ambiguous_quotes(validator, monkeypatch, speech, quote):
    q = QuestionNumerical(
        question_name="hours", question_text="How many?", min_value=0, max_value=8
    )
    monkeypatch.setattr(validator, "_quote", lambda *args: quote)
    assert validator.validate(q.to_dict(), speech) is None


def test_transport_failure_clarifies(validator, monkeypatch):
    def timeout(*args, **kwargs):
        raise httpx.ReadTimeout("timed out")

    monkeypatch.setattr(httpx, "post", timeout)
    q = QuestionNumerical(question_name="hours", question_text="How many?")
    assert validator.validate(q.to_dict(), "Probably three.") is None


def test_validate_quoted_label_for_enumerated_choice(validator, monkeypatch):
    from edsl import QuestionMultipleChoice

    q = QuestionMultipleChoice(
        question_name="drink",
        question_text="Which?",
        question_options=["Tea", "Coffee"],
        enumeration="letters",
    )
    monkeypatch.setattr(validator, "_quote", lambda *args: "coffee")
    mark, quote = validator.validate(q.to_dict(), "I drink coffee daily")
    assert mark.answer == "Coffee" and quote == "coffee"


@pytest.mark.parametrize(
    "response",
    [
        {
            "stop_reason": "max_tokens",
            "content": [{"type": "text", "text": '{"quote":"four"}'}],
        },
        {"stop_reason": "end_turn", "content": []},
        {"stop_reason": "end_turn", "content": [{"type": "text", "text": "four"}]},
        {"stop_reason": "end_turn", "content": [{"type": "tool_use"}]},
        {
            "stop_reason": "end_turn",
            "content": [{"type": "text", "text": '{"quote":"four","extra":1}'}],
        },
    ],
)
def test_incomplete_or_unexpected_model_output_clarifies(response):
    assert (
        TranscriptValidator.read_quote({"success": True, "response": response}) is None
    )


def test_spoken_sentence_advances_choice_once(tmp_path, validator, monkeypatch):
    from edsl import QuestionMultipleChoice

    survey = Survey(
        [
            QuestionMultipleChoice(
                question_name="mode",
                question_text="How did you travel?",
                question_options=["Train", "Bus", "Car"],
            ),
            QuestionFreeText(question_name="notes", question_text="Any comments?"),
        ]
    )
    calls = VoiceCalls(survey, tmp_path / "voice.db", validator=validator)
    transcripts = []

    def extract(prompt, transcript):
        transcripts.append(transcript)
        return "bus"

    monkeypatch.setattr(validator, "_quote", extract)
    calls.exchange("line", 0, channel="phone")
    reply = calls.exchange("line", 1, channel="phone", speech="It was bus.")
    assert "Any comments?" in reply.text
    assert calls.exchange("line", 1, channel="phone", speech="It was bus.") == reply
    calls.exchange("line", 2, channel="phone", speech="Fine.")
    assert transcripts == ["It was bus."]
    assert calls.results()[0].answer == {"mode": "Bus", "notes": "Fine."}
