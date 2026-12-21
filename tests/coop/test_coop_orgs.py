"""Coop org management: the request each method sends and what it returns."""

import pytest

from edsl.coop import Coop
from edsl.coop.exceptions import CoopServerResponseError

ORG_ID = "11111111-2222-4333-8444-555555555555"
MEMBER_ID = "66666666-7777-4888-9999-000000000000"


class FakeResponse:
    text = ""

    def __init__(self, body, status_code=200):
        self._body = body
        self.status_code = status_code

    def json(self):
        return self._body


@pytest.fixture
def coop(monkeypatch):
    sent = []
    replies = {}

    def send(self, uri, method, payload=None, params=None, **kwargs):
        sent.append((method, uri, payload, params))
        return replies.get((method, uri), FakeResponse({"message": "ok"}))

    monkeypatch.setattr(Coop, "_send_server_request", send)
    monkeypatch.setattr(Coop, "_resolve_server_response", lambda self, response: None)
    return Coop(api_key="test-key"), sent, replies


def test_create_org_posts_name_and_company(coop):
    client, sent, _ = coop

    client.create_org("Research", company_name="Acme")

    assert sent == [
        ("POST", "api/v0/orgs", {"name": "Research", "company_name": "Acme"}, None)
    ]


def test_list_orgs_returns_the_org_list(coop):
    client, sent, replies = coop
    replies[("GET", "api/v0/orgs")] = FakeResponse({"orgs": [{"id": ORG_ID}]})

    assert client.list_orgs() == [{"id": ORG_ID}]
    assert sent == [("GET", "api/v0/orgs", None, None)]


def test_get_org_sends_paging_and_optional_search(coop):
    client, sent, _ = coop

    client.get_org(ORG_ID)
    client.get_org(ORG_ID, search="bob@x.com", page=2, page_size=10)

    assert sent == [
        ("GET", f"api/v0/orgs/{ORG_ID}", None, {"page": 1, "page_size": 100}),
        (
            "GET",
            f"api/v0/orgs/{ORG_ID}",
            None,
            {"page": 2, "page_size": 10, "search_query": "bob@x.com"},
        ),
    ]


def test_update_org_leaves_company_out_unless_given(coop):
    client, sent, _ = coop

    client.update_org(ORG_ID, "Renamed")
    client.update_org(ORG_ID, "Renamed", company_name="")

    assert sent == [
        ("PATCH", f"api/v0/orgs/{ORG_ID}", {"name": "Renamed"}, None),
        ("PATCH", f"api/v0/orgs/{ORG_ID}", {"name": "Renamed", "company_name": ""}, None),
    ]


def test_member_calls_address_the_seat(coop):
    client, sent, _ = coop

    client.add_org_members(ORG_ID, ("a@x.com", "b@x.com"))
    client.remove_org_member(ORG_ID, MEMBER_ID)
    client.set_org_member_role(ORG_ID, MEMBER_ID, "admin")
    client.transfer_org_ownership(ORG_ID, "a@x.com")

    assert sent == [
        ("POST", f"api/v0/orgs/{ORG_ID}/members", {"emails": ["a@x.com", "b@x.com"]}, None),
        ("DELETE", f"api/v0/orgs/{ORG_ID}/members/{MEMBER_ID}", None, None),
        ("PATCH", f"api/v0/orgs/{ORG_ID}/members/{MEMBER_ID}/role", {"role": "admin"}, None),
        ("POST", f"api/v0/orgs/{ORG_ID}/owner", {"new_owner_email": "a@x.com"}, None),
    ]


def test_server_refusal_raises_with_its_status(coop, monkeypatch):
    client, _, _ = coop

    def refuse(self, response):
        raise CoopServerResponseError(
            "Org management is not enabled for this account.", status_code=403
        )

    monkeypatch.setattr(Coop, "_resolve_server_response", refuse)

    with pytest.raises(CoopServerResponseError) as refused:
        client.list_orgs()
    assert refused.value.status_code == 403
