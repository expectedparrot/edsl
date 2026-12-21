from dataclasses import replace
from unittest.mock import MagicMock

import pytest

from edsl import (
    QuestionCompute,
    QuestionDetectAI,
    QuestionFreeText,
    QuestionImageGeneration,
    QuestionInterview,
    QuestionRandom,
    Survey,
)
from edsl.coop.coop import Coop
from edsl.coop.exceptions import HumanizeSchemaValidationError
from edsl.examples.shared_state.survey_quota import build_survey
from edsl.questions import thinking_question

GROUPED = {"survey": {"presentation": "group"}}
TIMED = {
    "questions": {
        "extra": {"time_limit": {"duration": {"type": "fixed", "seconds": 60}}}
    }
}


def make_coop():
    coop = Coop.__new__(Coop)
    coop.url = "https://example.test"
    response = MagicMock()
    response.json.return_value = {"uuid": "hs-1"}
    coop._send_server_request = MagicMock(return_value=response)
    coop._resolve_server_response = MagicMock()
    coop.push = MagicMock(return_value={"uuid": "survey-1"})
    return coop


def quota_survey(*extra):
    survey, _ = build_survey()
    for question in extra:
        survey = survey.add_question(question)
    return survey


def free_text():
    return QuestionFreeText(question_name="extra", question_text="Anything else?")


def two_maps():
    """The quota survey, reading a second copy of its state as well."""
    survey = quota_survey()
    anchor, steps = next(iter(survey._state_reads.items()))
    survey._state_reads[anchor] = [
        *steps,
        replace(steps[0], state_id="second-map", step_id="second-read"),
    ]
    return survey


def grouped():
    """Each question in a group of its own. One of the state steps isn't on a compute
    question."""
    survey = quota_survey()
    for name in survey.question_names:
        survey.add_question_group(name, name, f"{name}_page")
    return survey


def grouped_compute_steps():
    survey = grouped()
    survey._state_writes.clear()
    return survey


REFUSED = {
    "interview": (
        lambda: quota_survey(
            QuestionInterview(
                question_name="extra", question_text="Tell me", interview_guide="Ask"
            )
        ),
        None,
        "interview questions",
    ),
    "thinking": (
        lambda: quota_survey(thinking_question(free_text(), model="test")),
        None,
        "thinking",
    ),
    "image": (
        lambda: quota_survey(
            QuestionImageGeneration(question_name="extra", question_text="A cat")
        ),
        None,
        "image generation",
    ),
    "AI detection": (
        lambda: quota_survey(
            QuestionDetectAI(
                question_name="extra", question_text="{{ experience.answer }}"
            )
        ),
        None,
        "AI detection",
    ),
    "random": (
        lambda: quota_survey(QuestionRandom(question_name="extra")),
        None,
        "random",
    ),
    "time limit": (lambda: quota_survey(free_text()), TIMED, "time limits"),
    "two maps": (two_maps, None, "more than one state map"),
    "grouped": (grouped, GROUPED, r"grouped pages yet \(respondent_type\)"),
}
ALLOWED = {
    "quota": (quota_survey, None),
    "compute": (
        lambda: quota_survey(
            QuestionCompute(question_name="extra", question_text="{{ 1 + 1 }}")
        ),
        None,
    ),
    "groups shown one by one": (grouped, None),
    "compute steps in groups of their own": (grouped_compute_steps, GROUPED),
    "time limit without state": (lambda: Survey([free_text()]), TIMED),
}


@pytest.mark.parametrize("make_survey, schema, message", REFUSED.values(), ids=REFUSED)
def test_unsupported_state_is_refused_before_anything_is_sent(
    make_survey, schema, message
):
    coop = make_coop()
    with pytest.raises(HumanizeSchemaValidationError, match=message):
        coop.create_human_survey(make_survey(), humanize_schema=schema)
    coop.push.assert_not_called()
    coop._send_server_request.assert_not_called()


@pytest.mark.parametrize("make_survey, schema", ALLOWED.values(), ids=ALLOWED)
def test_supported_surveys_are_published(make_survey, schema):
    coop = make_coop()
    coop.create_human_survey(make_survey(), humanize_schema=schema)
    coop.push.assert_called_once()
