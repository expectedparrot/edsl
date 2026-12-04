from unittest.mock import MagicMock

from edsl import QuestionLinearScale, Survey
from edsl.coop.coop import Coop


def make_survey():
    return Survey(
        [
            QuestionLinearScale(
                question_name="satisfaction",
                question_text="How satisfied are you?",
                question_options=[1, 2, 3, 4, 5],
                option_labels={1: "Very dissatisfied", 5: "Very satisfied"},
            )
        ]
    ).randomize_scale_direction("satisfaction")


def make_coop():
    coop = Coop.__new__(Coop)
    coop.url = "https://example.test"
    response = MagicMock()
    response.json.return_value = {"uuid": "hs-1", "preview_uuid": "pv-1"}
    coop._send_server_request = MagicMock(return_value=response)
    coop._resolve_server_response = MagicMock()
    coop.push = MagicMock(return_value={"uuid": "survey-1"})
    return coop


def test_humanize_accepts_scale_direction_randomization():
    coop = make_coop()

    coop.create_human_survey(make_survey())

    pushed = coop.push.call_args.kwargs["object"]
    assert pushed.scale_direction_randomization["questions"] == ["satisfaction"]


def test_humanize_preview_accepts_scale_direction_randomization():
    coop = make_coop()

    url = coop.get_survey_preview_url(make_survey())

    payload = coop._send_server_request.call_args.kwargs["payload"]
    policy = payload["survey_json"]["scale_direction_randomization"]
    assert policy["questions"] == ["satisfaction"]
    assert url == "https://example.test/home/human-surveys/preview/pv-1"
