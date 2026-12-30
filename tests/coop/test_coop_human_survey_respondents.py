"""Tests for respondent listing filters and webhook signature checks.

The server response is mocked, so these tests do not need a running Coop.
"""

import base64
import hashlib
import hmac
import json
import os
from datetime import datetime, timezone
from unittest.mock import Mock, patch

import pytest

from edsl.coop import Coop, WebhookVerificationError, verify_webhook

URI = "api/v0/human-surveys/survey-uuid/respondents"


def server_response(content: dict) -> Mock:
    response = Mock()
    response.status_code = 200
    response.headers = {}
    response.text = str(content)
    response.json.return_value = content
    return response


def page(respondents, page_number=1, total_pages=1):
    return server_response(
        {
            "respondents": respondents,
            "total": len(respondents),
            "page": page_number,
            "page_size": 50,
            "total_pages": total_pages,
        }
    )


@pytest.mark.parametrize(
    "kwargs, params",
    [
        ({}, {"page": 1, "page_size": 50}),
        (
            {"status": ["in_progress", "completed"]},
            {"page": 1, "page_size": 50, "status": "in_progress,completed"},
        ),
        ({"status": "completed"}, {"page": 1, "page_size": 50, "status": "completed"}),
        (
            {"updated_since": datetime(2026, 6, 1, 12, tzinfo=timezone.utc)},
            {"page": 1, "page_size": 50, "updated_since": "2026-06-01T12:00:00+00:00"},
        ),
        (
            {"updated_since": "2026-06-01T12:00:00Z"},
            {"page": 1, "page_size": 50, "updated_since": "2026-06-01T12:00:00Z"},
        ),
        ({"link_expired": True}, {"page": 1, "page_size": 50, "link_expired": "true"}),
        ({"link_expired": False}, {"page": 1, "page_size": 50, "link_expired": "false"}),
    ],
)
def test_filters_become_query_parameters(kwargs, params):
    coop = Coop(api_key="b")
    with patch.object(coop, "_send_server_request", return_value=page([])) as send:
        coop.get_human_survey_respondents("survey-uuid", **kwargs)
    send.assert_called_once_with(uri=URI, method="GET", params=params)


def test_every_page_keeps_the_filters():
    coop = Coop(api_key="b")
    pages = [
        page([{"agent_index": 0}], page_number=1, total_pages=2),
        page([{"agent_index": 1}], page_number=2, total_pages=2),
    ]
    with patch.object(coop, "_send_server_request", side_effect=pages) as send:
        found = coop._get_all_human_survey_respondents(
            "survey-uuid", status="in_progress", link_expired=True
        )
    assert [r["agent_index"] for r in found] == [0, 1]
    assert [c.kwargs["params"]["status"] for c in send.call_args_list] == [
        "in_progress",
        "in_progress",
    ]
    assert [c.kwargs["params"]["link_expired"] for c in send.call_args_list] == [
        "true",
        "true",
    ]
    assert [c.kwargs["params"]["page"] for c in send.call_args_list] == [1, 2]


# A throwaway signing secret in the route's format, made per test run.
SECRET = "whsec_" + base64.b64encode(os.urandom(32)).decode()
SENT_AT = 1_780_000_000


def signed(body: bytes, *, message_id="evt-1", timestamp=SENT_AT, secret=SECRET):
    key = base64.b64decode(secret.removeprefix("whsec_"))
    digest = hmac.new(
        key, f"{message_id}.{timestamp}.".encode() + body, hashlib.sha256
    ).digest()
    return {
        "Webhook-Id": message_id,
        "Webhook-Timestamp": str(timestamp),
        "Webhook-Signature": "v1," + base64.b64encode(digest).decode(),
    }


BODY = json.dumps(
    {
        "event_id": "evt-1",
        "event_type": "human_survey_respondent.started",
        "respondent_uuid": "resp-1",
    }
).encode()


def test_verify_webhook_returns_the_event():
    event = verify_webhook(BODY, signed(BODY), SECRET, now=SENT_AT + 10)
    assert event["event_type"] == "human_survey_respondent.started"
    assert event["respondent_uuid"] == "resp-1"


def test_verify_webhook_accepts_any_listed_signature():
    headers = signed(BODY)
    headers["Webhook-Signature"] = "v1,bm90LXRoaXMtb25l " + headers["Webhook-Signature"]
    assert verify_webhook(BODY.decode(), headers, SECRET, now=SENT_AT)["event_id"] == "evt-1"


@pytest.mark.parametrize(
    "change",
    [
        lambda h, b: (h, b.replace(b"resp-1", b"resp-2")),
        lambda h, b: ({**h, "Webhook-Id": "evt-2"}, b),
        lambda h, b: ({k: v for k, v in h.items() if k != "Webhook-Signature"}, b),
        lambda h, b: ({**h, "Webhook-Signature": "v2,abc"}, b),
        lambda h, b: ({**h, "Webhook-Timestamp": "soon"}, b),
    ],
)
def test_verify_webhook_refuses_tampering(change):
    headers, body = change(signed(BODY), BODY)
    with pytest.raises(WebhookVerificationError):
        verify_webhook(body, headers, SECRET, now=SENT_AT)


def test_verify_webhook_refuses_old_requests_and_other_secrets():
    with pytest.raises(WebhookVerificationError):
        verify_webhook(BODY, signed(BODY), SECRET, now=SENT_AT + 301)
    other = "whsec_" + base64.b64encode(b"another key of thirty-two bytes!").decode()
    with pytest.raises(WebhookVerificationError):
        verify_webhook(BODY, signed(BODY, secret=other), SECRET, now=SENT_AT)


@pytest.mark.parametrize("action", ["expire", "reopen"])
def test_link_changes_name_respondents_by_uuid_or_index(action):
    coop = Coop(api_key="b")
    result = {"changed": [], "unchanged": []}
    with patch.object(
        coop, "_send_server_request", return_value=server_response(result)
    ) as send:
        returned = getattr(coop, f"{action}_human_survey_respondent_links")(
            "survey-uuid", respondent_uuids=["resp-1"], agent_indexes=[0, 4]
        )
    send.assert_called_once_with(
        uri=f"{URI}/{action}",
        method="POST",
        payload={"respondent_uuids": ["resp-1"], "agent_indexes": [0, 4]},
    )
    assert returned == result
