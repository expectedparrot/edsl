"""Humanize timing is a survey publication setting on the EDSL client."""

from copy import deepcopy

import pytest

from edsl import Coop, QuestionCompute, QuestionFreeText, Survey
from edsl.coop.coop_humanize_schema import HumanizeSchema, validate_humanize_schema
from edsl.coop.exceptions import HumanizeSchemaValidationError


def reading_survey():
    return Survey(
        [QuestionFreeText(question_name=n, question_text=n) for n in ("read", "recall")]
    )


def test_author_can_publish_timer_settings_without_changing_llm_survey(monkeypatch):
    survey = reading_survey()
    survey.add_question_group("read", "recall", "reading")
    source = survey.to_dict()
    settings = {
        "survey": {
            "presentation": "group",
            "page_timers": [
                {
                    "key": "reading",
                    "page": {"group": "reading"},
                    "metrics": ["page_submit", "click_count"],
                    "min_seconds": 2,
                    "auto_advance_seconds": 15,
                    "end_if_submit_before_seconds": 9,
                    "show_timer": True,
                    "source": {
                        "qid": "QID138",
                        "export_tag": "WNC-TIME",
                        "choice_ids": {"page_submit": "3", "click_count": "4"},
                    },
                }
            ],
        }
    }
    expected = deepcopy(settings)
    posted = []

    def send(self, *, uri, method, payload):
        posted.append((uri, payload))
        from requests import Response

        response = Response()
        response.status_code = 200
        response._content = b'{"uuid":"12345678-1234-1234-1234-123456789012"}'
        return response

    monkeypatch.setattr(
        Coop, "push", lambda *args, **kwargs: {"uuid": "test-survey-id"}
    )
    monkeypatch.setattr(Coop, "_send_server_request", send)
    survey.humanize(humanize_schema=settings)
    assert posted[0][0] == "api/v0/human-surveys"
    assert posted[0][1]["humanize_schema"] == expected
    assert settings == expected
    assert survey.to_dict() == source
    assert (
        HumanizeSchema.model_validate(settings).model_dump(exclude_unset=True)
        == settings
    )


def test_question_timer_and_disabled_deadline():
    schema = {
        "survey": {
            "page_timers": [
                {
                    "key": "read",
                    "page": {"question": "read"},
                    "min_seconds": 20,
                    "auto_advance_seconds": 0,
                }
            ]
        }
    }
    validate_humanize_schema(reading_survey(), schema)
    assert (
        HumanizeSchema.model_validate(schema).survey.page_timers[0].auto_advance_seconds
        is None
    )
    assert HumanizeSchema.model_validate({}).model_dump(exclude_unset=True) == {}


@pytest.mark.parametrize(
    "update",
    [
        {"page": {"question": "missing"}},
        {"page": {"group": "reading"}},
        {"page": {"group": "reading", "question": "read"}},
        {"key": "bad-key"},
        {"metrics": ["click_count", "click_count"]},
        {"metrics": ["latency"]},
        {"min_seconds": True},
        {"min_seconds": float("inf")},
        {"min_seconds": -1},
        {"end_if_submit_before_seconds": -1},
        {"source": {"export_tag": "TIME"}},
        {"extra": "unknown"},
    ],
)
def test_invalid_timer_fails_local_validation(update):
    timer = {"key": "t", "page": {"question": "read"}, **update}
    with pytest.raises(HumanizeSchemaValidationError):
        validate_humanize_schema(reading_survey(), {"survey": {"page_timers": [timer]}})


def test_timer_rejects_question_limit_and_duplicate_bindings():
    page = {"key": "t", "page": {"question": "read"}}
    schema = {"survey": {"page_timers": [page]}}
    with pytest.raises(HumanizeSchemaValidationError, match="time limit"):
        validate_humanize_schema(
            reading_survey(),
            schema
            | {
                "questions": {
                    "read": {
                        "time_limit": {"duration": {"type": "fixed", "seconds": 30}}
                    }
                }
            },
        )
    with pytest.raises(HumanizeSchemaValidationError, match="unique"):
        validate_humanize_schema(
            reading_survey(),
            {"survey": {"page_timers": [page, page | {"key": "other"}]}},
        )


def test_background_and_reserved_names_fail():
    timer = {"key": "t", "page": {"question": "read"}}
    schema = {"survey": {"page_timers": [timer]}}
    survey = Survey([QuestionCompute(question_name="read", question_text="x")])
    with pytest.raises(HumanizeSchemaValidationError, match="shown to a respondent"):
        validate_humanize_schema(survey, schema)
    survey = reading_survey()
    survey.add_question(
        QuestionFreeText(question_name="timing_t_page_submit", question_text="Taken")
    )
    with pytest.raises(HumanizeSchemaValidationError, match="overwrite"):
        validate_humanize_schema(survey, schema)


def test_automatic_deadline_can_precede_manual_next():
    config = {
        "key": "read",
        "page": {"question": "read"},
        "min_seconds": 10,
        "auto_advance_seconds": 6,
    }
    schema = {"survey": {"page_timers": [config]}}
    validate_humanize_schema(reading_survey(), schema)
    (timer,) = HumanizeSchema.model_validate(schema).survey.page_timers
    assert (timer.min_seconds, timer.auto_advance_seconds) == (10, 6)


@pytest.mark.parametrize(
    "display",
    [
        True,
        False,
        {"direction": "up"},
        {"direction": "down", "start_seconds": 0},
        {"direction": "down", "start_seconds": 2.5},
    ],
)
def test_visible_clock_round_trip(display):
    timer = {"key": "read", "page": {"question": "read"}, "show_timer": display}
    schema = {"survey": {"page_timers": [timer]}}
    validate_humanize_schema(reading_survey(), schema)
    assert (
        HumanizeSchema.model_validate(schema).model_dump(exclude_unset=True) == schema
    )


@pytest.mark.parametrize(
    "display",
    [
        {"direction": "other"},
        {"direction": "down"},
        {"direction": "up", "start_seconds": 1},
        {"direction": "down", "start_seconds": -1},
        {"direction": "down", "start_seconds": True},
        {"direction": "down", "start_seconds": float("inf")},
    ],
)
def test_invalid_clock_display(display):
    timer = {"key": "read", "page": {"question": "read"}, "show_timer": display}
    with pytest.raises(HumanizeSchemaValidationError):
        validate_humanize_schema(reading_survey(), {"survey": {"page_timers": [timer]}})


def test_repeated_export_tag_requires_distinct_import_ids():
    timers = [
        {
            "key": name,
            "page": {"question": name},
            "source": {"qid": qid, "export_tag": "Time"},
        }
        for name, qid in [("read", "QID21"), ("recall", "QID20")]
    ]
    schema = {"survey": {"page_timers": timers}}
    validate_humanize_schema(reading_survey(), schema)
    timers[1]["source"]["qid"] = "QID21"
    with pytest.raises(HumanizeSchemaValidationError, match="QIDs"):
        validate_humanize_schema(reading_survey(), schema)
    timers[1]["source"]["export_tag"] = "AnotherTime"
    validate_humanize_schema(reading_survey(), schema)


def test_repeated_placements_share_source_identity_and_metrics():
    timers = [
        {"key": name, "page": {"question": name}, "source": {"qid": "QID1", "export_tag": "Time", "placement": name}}
        for name in ["read", "recall"]
    ]
    schema = {"survey": {"page_timers": timers}}
    validate_humanize_schema(reading_survey(), schema)
    timers[0]["metrics"] = ["page_submit"]
    with pytest.raises(HumanizeSchemaValidationError, match="same source metrics"):
        validate_humanize_schema(reading_survey(), schema)
    timers[1]["metrics"] = ["page_submit"]
    timers[1]["source"]["placement"] = "read"
    with pytest.raises(HumanizeSchemaValidationError, match="unique placement"):
        validate_humanize_schema(reading_survey(), schema)


def test_shared_timers_require_distinct_sources_and_compatible_page_controls():
    first = {
        "key": "clock", "page": {"question": "read"},
        "source": {"qid": "QID1", "export_tag": "TIME"},
        "show_timer": {"direction": "down", "start_seconds": 60},
    }
    second = {
        "key": "limit", "page": {"question": "read"},
        "source": {"qid": "QID2", "export_tag": "TIME"},
        "show_timer": True, "auto_advance_seconds": 60,
    }
    schema = {"survey": {"page_timers": [first, second]}}
    validate_humanize_schema(reading_survey(), schema)
    for update in [
        {"source": first["source"]}, {"source": None}, {"key": "clock"},
        {"show_timer": {"direction": "up"}}, {"auto_advance_seconds": 20},
    ]:
        with pytest.raises(HumanizeSchemaValidationError):
            validate_humanize_schema(
                reading_survey(), {"survey": {"page_timers": [first, second | update]}}
            )
