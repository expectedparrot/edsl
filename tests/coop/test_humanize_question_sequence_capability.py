from unittest.mock import MagicMock

import pytest

from edsl import QuestionFreeText, Survey
from edsl.coop.coop import Coop


def _questions():
    return [
        QuestionFreeText(question_name=name, question_text=f"{name}?")
        for name in ("q1", "q2", "q3")
    ]


def sampled_survey():
    return Survey(_questions()).sample_questions(["q1", "q2", "q3"], 2, ["q1"])


def ordered_survey():
    return Survey(_questions()).randomize_question_order("block", ["q1", "q2", "q3"])


def make_coop():
    coop = Coop.__new__(Coop)
    coop.url = "https://example.test"
    response = MagicMock()
    response.json.return_value = {"uuid": "hs-1", "preview_uuid": "pv-1"}
    coop._send_server_request = MagicMock(return_value=response)
    coop._resolve_server_response = MagicMock()
    coop.push = MagicMock(return_value={"uuid": "survey-1"})
    return coop


POLICIES = pytest.mark.parametrize(
    "make_survey, policy",
    [(sampled_survey, "question_sampling"), (ordered_survey, "question_order")],
    ids=["sampling", "order"],
)


@POLICIES
def test_humanize_accepts_the_policy(make_survey, policy):
    coop = make_coop()
    survey = make_survey()

    coop.create_human_survey(survey)

    pushed = coop.push.call_args.kwargs["object"]
    assert getattr(pushed, policy) == getattr(survey, policy)


@POLICIES
def test_humanize_preview_accepts_the_policy(make_survey, policy):
    coop = make_coop()
    survey = make_survey()

    url = coop.get_survey_preview_url(survey)

    payload = coop._send_server_request.call_args.kwargs["payload"]
    assert payload["survey_json"][policy] == getattr(survey, policy)
    assert url == "https://example.test/home/human-surveys/preview/pv-1"
