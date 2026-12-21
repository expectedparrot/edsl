"""Coop object permissions: roles for people and the org, push-time sharing,
ownership transfer, and the ``obj.coop`` accessor."""

import json
import shutil
import zipfile
from types import SimpleNamespace

import pytest

from edsl import Survey
from edsl.coop import Coop
from edsl.coop.coop_sharing import normalize_role
from edsl.coop.exceptions import CoopServerResponseError, CoopValueError
import edsl.coop.coop as coop_module

OBJECT_UUID = "11111111-2222-4333-8444-555555555555"
PERMISSIONS_URI = f"api/v0/object/{OBJECT_UUID}/permissions"
OWNER_URI = f"api/v0/object/{OBJECT_UUID}/owner"


class FakeResponse:
    text = ""

    def __init__(self, body, status_code=200):
        self._body = body
        self.status_code = status_code

    def json(self):
        return self._body


@pytest.fixture
def coop(monkeypatch):
    """A Coop whose server keeps one object, owned by ``server.owner``."""
    sent = []
    server = SimpleNamespace(
        owner={"username": "alice", "email": "alice@x.com"},
        missing_routes=False,
        transfers_on_confirm=True,
        # The new owner is outside the owner's org, so they are only offered it.
        offers_only=False,
    )

    def permissions():
        return {
            "my_role": "owner",
            "owner": server.owner,
            "users": [{"email": "bob@x.com", "username": "bob", "role": "editor"}],
            "pending": [{"email": "new@x.com", "role": "viewer"}],
        }

    def send(self, uri, method, payload=None, params=None, **kwargs):
        sent.append((method, uri, payload))
        if server.missing_routes and uri.startswith(f"api/v0/object/{OBJECT_UUID}/"):
            return FakeResponse({"detail": "Not Found"}, 404)
        if uri == "api/v0/object/push":
            return FakeResponse(
                {"signed_url": "https://gcs.test/put", "object_uuid": OBJECT_UUID,
                 "owner_username": "alice", "alias": "study", "visibility": "private"}
            )
        if uri == PERMISSIONS_URI:
            return FakeResponse(permissions())
        if uri == "api/v0/object/metadata":
            return FakeResponse(
                {"uuid": OBJECT_UUID, "alias": "study", "owner_username": server.owner["username"]}
            )
        if uri == OWNER_URI and server.offers_only:
            return FakeResponse(
                {"status": "pending", "owner": server.owner, "alias": "study",
                 "pending_owner": {"username": "carol", "email": payload["new_owner_email"]}}
            )
        if uri == OWNER_URI:
            server.owner = {"username": "carol", "email": payload["new_owner_email"]}
            return FakeResponse({"status": "transferred", "owner": server.owner, "alias": None})
        if uri == "api/v0/object/transfers":
            return FakeResponse([{"object_uuid": OBJECT_UUID, "from_user": server.owner}])
        if uri == "api/v0/object/confirm-upload" and (payload or {}).get("owner_email"):
            if server.transfers_on_confirm:
                server.owner = {"username": "carol", "email": payload["owner_email"]}
        return FakeResponse({"processing_started": True})

    class Uploaded:
        status_code = 200

    monkeypatch.setattr(Coop, "_send_server_request", send)
    monkeypatch.setattr(Coop, "_resolve_server_response", lambda self, response: None)
    monkeypatch.setattr(Coop, "_resolve_gcs_response", lambda self, response: None, raising=False)
    monkeypatch.setattr(coop_module.requests, "put", lambda *args, **kwargs: Uploaded())
    return Coop(api_key="test-key"), sent, server


def _calls(sent, uri):
    return [(method, payload) for method, sent_uri, payload in sent if sent_uri == uri]


@pytest.mark.parametrize(
    "role, expected",
    [("view", "viewer"), ("Comment", "commenter"), ("edit", "editor"), ("editor", "editor"), (None, None)],
)
def test_roles_take_short_or_full_names(role, expected):
    assert normalize_role(role) == expected


def test_an_unknown_role_is_refused_before_any_request(coop):
    client, sent, _ = coop

    with pytest.raises(CoopValueError, match="Unknown role"):
        client.share(OBJECT_UUID, "bob@x.com", "owner")
    with pytest.raises(CoopValueError, match="Unknown role"):
        client.push(Survey.example(), share_with={"bob@x.com": "admin"})

    assert sent == []


def test_people_and_the_org_change_in_one_request(coop):
    client, sent, _ = coop

    client.update_permissions(
        OBJECT_UUID, users={"bob@x.com": "edit", "eve@x.com": None}, org_role="view", notify=False
    )

    assert _calls(sent, PERMISSIONS_URI) == [(
        "PATCH",
        {"users": [{"user": "bob@x.com", "role": "editor"}, {"user": "eve@x.com", "role": None}],
         "org": {"role": "viewer"}, "notify": False, "notify_org": True},
    )]


def test_org_access_is_left_alone_unless_named(coop):
    client, sent, _ = coop

    client.share(OBJECT_UUID, "bob@x.com", "comment")
    client.unshare(OBJECT_UUID, "bob@x.com")
    client.share_with_org(OBJECT_UUID, None)

    payloads = [payload for _, payload in _calls(sent, PERMISSIONS_URI)]
    assert ["org" in payload for payload in payloads] == [False, False, True]
    assert payloads[0]["users"] == [{"user": "bob@x.com", "role": "commenter"}]
    assert payloads[1]["users"] == [{"user": "bob@x.com", "role": None}]
    assert payloads[2]["org"] == {"role": None}


def test_nothing_to_change_is_refused(coop):
    client, _, _ = coop

    with pytest.raises(CoopValueError, match="Nothing to change"):
        client.update_permissions(OBJECT_UUID)
    with pytest.raises(CoopValueError, match="unshare"):
        client.share(OBJECT_UUID, "bob@x.com", None)


def test_an_older_server_says_it_lacks_sharing(coop):
    client, _, server = coop
    server.missing_routes = True

    with pytest.raises(CoopServerResponseError, match="doesn't support"):
        client.get_permissions(OBJECT_UUID)


def test_the_old_methods_keep_their_shapes(coop):
    client, _, _ = coop

    assert client.get_object_shared_users(OBJECT_UUID) == {
        "shared_with": [{"username": "bob", "email": "bob@x.com", "role": "editor"}],
        "unregistered_shared_with": [{"email": "new@x.com", "role": "viewer"}],
    }
    assert client.share_object(OBJECT_UUID, "bob", "edit") == {
        "message": "Successfully shared with bob.", "username": "bob", "email": "bob@x.com",
    }
    assert client.unshare_object(OBJECT_UUID, "bob") == {"message": "Removed access for bob."}


def test_transfer_names_the_new_owner(coop):
    client, sent, _ = coop

    result = client.transfer_ownership(OBJECT_UUID, "carol@x.com", drop_alias=True)

    assert result["owner"]["email"] == "carol@x.com"
    assert _calls(sent, OWNER_URI) == [
        ("POST", {"new_owner_email": "carol@x.com", "drop_alias": True})
    ]


def test_someone_outside_the_org_is_only_offered_it(coop):
    client, _, server = coop
    server.offers_only = True

    result = client.transfer_ownership(OBJECT_UUID, "carol@x.com")

    assert result["status"] == "pending"
    assert result["owner"]["email"] == "alice@x.com"
    assert result["pending_owner"]["email"] == "carol@x.com"


def test_offers_are_listed_accepted_declined_and_withdrawn(coop):
    client, sent, _ = coop

    assert client.ownership_offers()[0]["object_uuid"] == OBJECT_UUID
    client.accept_ownership(OBJECT_UUID, drop_alias=True)
    client.decline_ownership(OBJECT_UUID)
    client.withdraw_ownership_offer(OBJECT_UUID)

    assert [(method, uri, payload) for method, uri, payload in sent] == [
        ("GET", "api/v0/object/transfers", None),
        ("POST", f"{OWNER_URI}/accept", {"drop_alias": True}),
        ("POST", f"{OWNER_URI}/decline", None),
        ("DELETE", f"{OWNER_URI}/offer", None),
    ]


def test_push_shares_before_confirming_and_hands_over_on_confirm(coop):
    client, sent, _ = coop

    info = client.push(
        Survey.example(), share_with={"bob@x.com": "edit"}, org_role="view", owner_email="carol@x.com"
    )

    order = [(method, uri) for method, uri, _ in sent if uri != "api/v0/object/check-format"]
    assert order == [
        ("POST", "api/v0/object/push"),
        ("PATCH", PERMISSIONS_URI),
        ("POST", "api/v0/object/confirm-upload"),
        ("GET", PERMISSIONS_URI),
    ]
    push_payload = _calls(sent, "api/v0/object/push")[0][1]
    confirm_payload = _calls(sent, "api/v0/object/confirm-upload")[0][1]
    assert push_payload["owner_email"] == confirm_payload["owner_email"] == "carol@x.com"
    assert info["alias_url"].endswith("/content/carol/study")


def test_push_without_sharing_sends_nothing_extra(coop):
    client, sent, _ = coop

    client.push(Survey.example())

    assert _calls(sent, PERMISSIONS_URI) == []
    assert "owner_email" not in _calls(sent, "api/v0/object/push")[0][1]


def test_a_server_that_ignores_the_new_owner_is_an_error(coop):
    client, _, server = coop
    server.transfers_on_confirm = False

    with pytest.raises(CoopServerResponseError, match="didn't make carol@x.com its owner"):
        client.push(Survey.example(), owner_email="carol@x.com")


def test_an_object_remembers_its_coop_copy_after_push(coop):
    _, sent, _ = coop
    survey = Survey.example()

    with pytest.raises(CoopValueError, match="isn't on Coop yet"):
        survey.coop.share("bob@x.com")

    survey.coop.push(share_with={"bob@x.com": "view"})
    survey.coop.share_with_org("comment")
    survey.coop.transfer_owner("carol@x.com")

    assert survey.coop.uuid == OBJECT_UUID
    assert [method for method, _ in _calls(sent, PERMISSIONS_URI)] == ["PATCH", "PATCH"]
    assert len(_calls(sent, OWNER_URI)) == 1


def test_a_kept_accessor_follows_the_server_of_the_latest_push(coop, monkeypatch):
    staging = "https://chick.expectedparrot.com"
    servers = []
    send = Coop._send_server_request
    monkeypatch.setattr(
        Coop,
        "_send_server_request",
        lambda self, *args, **kwargs: servers.append(self.url) or send(self, *args, **kwargs),
    )
    survey = Survey.example()
    access = survey.coop

    survey.push(expected_parrot_url=staging)
    servers.clear()
    access.permissions()

    assert servers == [staging]


def test_a_plain_push_also_remembers_the_copy(coop):
    survey = Survey.example()

    survey.push()

    assert survey.coop.uuid == OBJECT_UUID


def test_the_class_form_takes_an_identifier(coop):
    _, sent, _ = coop

    Survey.coop.share(OBJECT_UUID, "bob@x.com", "edit")
    Survey.coop.at(OBJECT_UUID).unshare_with_org()
    Survey.coop.update_permissions(OBJECT_UUID, users={"bob@x.com": None})

    payloads = [payload for _, payload in _calls(sent, PERMISSIONS_URI)]
    assert payloads[0]["users"] == [{"user": "bob@x.com", "role": "editor"}]
    assert payloads[1]["org"] == {"role": None}
    assert "org" not in payloads[2]


@pytest.mark.skipif(shutil.which("git") is None, reason="package tests require git")
def test_a_package_push_shares_hands_over_and_commits_the_new_owner(tmp_path, coop):
    _, sent, _ = coop
    package_path = tmp_path / "survey.ep"
    survey = Survey.example()
    survey.git.save(package_path)

    result = survey.coop.push(share_with={"bob@x.com": "edit"}, owner_email="carol@x.com")

    with zipfile.ZipFile(package_path) as archive:
        coop_info = json.loads(archive.read("coop_info.json"))
    assert coop_info["alias_url"].endswith("/content/carol/study")
    assert result["coop_info"] == coop_info
    assert result["commit"] == survey.git.commit
    assert Survey.git.load(package_path, sync_coop=False).coop.uuid == OBJECT_UUID
    assert [method for method, _ in _calls(sent, PERMISSIONS_URI)] == ["PATCH"]
    assert _calls(sent, OWNER_URI) == [
        ("POST", {"new_owner_email": "carol@x.com", "drop_alias": True})
    ]


@pytest.mark.skipif(shutil.which("git") is None, reason="package tests require git")
def test_a_package_offered_to_someone_keeps_its_owner_until_they_accept(tmp_path, coop):
    _, _, server = coop
    server.offers_only = True
    package_path = tmp_path / "survey.ep"
    survey = Survey.example()
    survey.git.save(package_path)

    result = survey.coop.push(owner_email="carol@x.com")

    assert result["transfer"]["status"] == "pending"
    with zipfile.ZipFile(package_path) as archive:
        coop_info = json.loads(archive.read("coop_info.json"))
    assert coop_info["alias_url"].endswith("/content/alice/study")
