"""ep orgs: org creation and membership against a fake Coop."""

import json
import shlex

import pytest
from click.testing import CliRunner

import edsl.coop
from edsl.__main__ import app
from edsl.coop.exceptions import CoopServerResponseError

ORG_ID = "11111111-2222-4333-8444-555555555555"
OTHER_ORG_ID = "22222222-3333-4444-8555-666666666666"
ANA_SEAT = "33333333-4444-4555-8666-777777777777"
BEN_SEAT = "44444444-5555-4666-8777-888888888888"


@pytest.fixture
def server(monkeypatch):
    """A fake Coop with one administered org, recording every call."""
    state = {
        "has_api_key": True,
        "orgs": [{"id": ORG_ID, "name": "Research"}],
        "members": [
            {"id": ANA_SEAT, "email": "ana@acme.com", "role": "user"},
            {"id": BEN_SEAT, "email": "ben@acme.com", "role": "user"},
        ],
        "refusal": None,
        "calls": [],
    }

    class FakeCoop:
        def __init__(self, api_key=None, url=None, *, interactive=True):
            assert interactive is False
            self.has_api_key = state["has_api_key"]

        def _record(self, name, *args, **kwargs):
            state["calls"].append((name, args, kwargs))
            if state["refusal"]:
                raise state["refusal"]

        def create_org(self, name, company_name=""):
            self._record("create_org", name, company_name=company_name)
            return {"message": f"Org {name} created.", "org": {"id": ORG_ID}}

        def list_orgs(self):
            self._record("list_orgs")
            return state["orgs"]

        def get_org(self, org_id, search=None, page=1, page_size=100):
            self._record(
                "get_org", org_id, search=search, page=page, page_size=page_size
            )
            members = [
                m
                for m in state["members"]
                if not search or search.lower() in m["email"].lower()
            ]
            return {"org": {"id": org_id}, "members": members}

        def update_org(self, org_id, name, company_name=None):
            self._record("update_org", org_id, name, company_name=company_name)
            return {"message": f"Org renamed to {name}."}

        def add_org_members(self, org_id, emails):
            self._record("add_org_members", org_id, tuple(emails))
            return {"added": list(emails), "already_members": [], "not_added": []}

        def remove_org_member(self, org_id, member_id):
            self._record("remove_org_member", org_id, member_id)
            return {"message": "Removed."}

        def set_org_member_role(self, org_id, member_id, role):
            self._record("set_org_member_role", org_id, member_id, role)
            return {"message": f"Role updated to {role}."}

        def transfer_org_ownership(self, org_id, new_owner_email):
            self._record("transfer_org_ownership", org_id, new_owner_email)
            return {"message": f"{new_owner_email} now owns Research."}

    monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)
    return state


def invoke(*args):
    result = CliRunner().invoke(app, ["orgs", *args])
    return result, json.loads(result.output)


def calls_named(server, name):
    return [call for call in server["calls"] if call[0] == name]


def test_orgs_group_lists_its_commands():
    result, out = invoke()

    assert result.exit_code == 0, result.output
    assert out["data"]["commands"] == [
        "add-members",
        "create",
        "list",
        "remove-member",
        "rename",
        "set-role",
        "show",
        "transfer",
    ]


def test_create_sends_name_and_company(server):
    result, out = invoke("create", "--name", "Research", "--company", "Acme")

    assert result.exit_code == 0, result.output
    assert out["status"] == "ok"
    assert out["data"]["org"]["id"] == ORG_ID
    assert server["calls"] == [("create_org", ("Research",), {"company_name": "Acme"})]


def test_list_wraps_the_orgs(server):
    result, out = invoke("list")

    assert result.exit_code == 0, result.output
    assert out["data"] == {"orgs": server["orgs"]}


def test_client_never_prompts_and_its_notices_stay_off_stdout(server, monkeypatch):
    from edsl.coop.coop import _interactive_prompts

    prompts_allowed = []

    def noisy_list_orgs(self):
        prompts_allowed.append(_interactive_prompts.get())
        print("A new version of EDSL is available.")
        return server["orgs"]

    monkeypatch.setattr(edsl.coop.Coop, "list_orgs", noisy_list_orgs)
    result = CliRunner().invoke(app, ["orgs", "list"])

    assert result.exit_code == 0, result.output
    assert prompts_allowed == [False]
    assert json.loads(result.stdout)["data"] == {"orgs": server["orgs"]}
    assert "A new version of EDSL is available." in result.stderr


def test_show_defaults_to_the_only_administered_org(server):
    result, out = invoke("show")

    assert result.exit_code == 0, result.output
    assert out["data"]["org"]["id"] == ORG_ID
    assert calls_named(server, "get_org") == [
        ("get_org", (ORG_ID,), {"search": None, "page": 1, "page_size": 100})
    ]


def test_explicit_org_skips_the_lookup(server):
    result, _ = invoke("rename", "--org", OTHER_ORG_ID, "--name", "Renamed")

    assert result.exit_code == 0, result.output
    assert calls_named(server, "list_orgs") == []
    assert server["calls"] == [
        ("update_org", (OTHER_ORG_ID, "Renamed"), {"company_name": None})
    ]


def test_no_administered_org_points_to_create(server):
    server["orgs"] = []

    result, out = invoke("show")

    assert result.exit_code == 3
    assert out["error"]["code"] == "NOT_FOUND"
    assert "ep orgs create" in out["error"]["suggestion"]


def test_several_administered_orgs_require_org(server):
    server["orgs"].append({"id": OTHER_ORG_ID, "name": "Ops"})

    result, out = invoke("add-members", "--email", "cara@acme.com")

    assert result.exit_code == 2
    assert out["error"]["code"] == "USAGE_ERROR"
    assert [org["id"] for org in out["error"]["details"]] == [ORG_ID, OTHER_ORG_ID]
    assert calls_named(server, "add_org_members") == []


def test_add_members_sends_every_email(server):
    result, out = invoke("add-members", "--email", "a@x.com", "--email", "b@x.com")

    assert result.exit_code == 0, result.output
    assert out["data"]["added"] == ["a@x.com", "b@x.com"]
    assert calls_named(server, "add_org_members") == [
        ("add_org_members", (ORG_ID, ("a@x.com", "b@x.com")), {})
    ]


def test_member_commands_resolve_the_seat_by_email(server):
    removed, _ = invoke("remove-member", "--email", "BEN@acme.com")
    promoted, _ = invoke("set-role", "--email", "ana@acme.com", "--role", "admin")

    assert removed.exit_code == 0, removed.output
    assert promoted.exit_code == 0, promoted.output
    assert calls_named(server, "remove_org_member") == [
        ("remove_org_member", (ORG_ID, BEN_SEAT), {})
    ]
    assert calls_named(server, "set_org_member_role") == [
        ("set_org_member_role", (ORG_ID, ANA_SEAT, "admin"), {})
    ]


def test_unknown_member_email_is_not_found(server):
    result, out = invoke("remove-member", "--email", "zoe@acme.com")

    assert result.exit_code == 3
    assert out["error"]["code"] == "NOT_FOUND"
    assert calls_named(server, "remove_org_member") == []


def test_transfer_sends_the_new_owner_email(server):
    result, out = invoke("transfer", "--email", " ana@acme.com ")

    assert result.exit_code == 0, result.output
    assert out["data"]["message"] == "ana@acme.com now owns Research."
    assert calls_named(server, "transfer_org_ownership") == [
        ("transfer_org_ownership", (ORG_ID, "ana@acme.com"), {})
    ]


def test_missing_flag_reports_feature_not_enabled(server):
    server["refusal"] = CoopServerResponseError(
        "Org management is not enabled for this account.", status_code=403
    )

    result, out = invoke("list")

    assert result.exit_code == 4
    assert out["error"]["code"] == "FEATURE_NOT_ENABLED"
    assert "org management" in out["error"]["suggestion"]


@pytest.mark.parametrize(
    ("status_code", "code", "exit_code"),
    [
        (400, "VALIDATION_ERROR", 5),
        (403, "FORBIDDEN", 4),
        (404, "NOT_FOUND", 3),
        (500, "REMOTE_ERROR", 6),
    ],
)
def test_server_errors_map_to_cli_codes(server, status_code, code, exit_code):
    server["refusal"] = CoopServerResponseError("Refused.", status_code=status_code)

    result, out = invoke("create", "--name", "Research")

    assert result.exit_code == exit_code
    assert out["error"] == {"code": code, "message": "Refused."}


def test_missing_api_key_is_an_auth_error(server):
    server["has_api_key"] = False

    result, out = invoke("list")

    assert result.exit_code == 4
    assert out["error"]["code"] == "AUTH_ERROR"
    assert server["calls"] == []


def test_help_examples_run(server):
    help_output = CliRunner().invoke(app, ["orgs", "--help"]).output
    examples = [
        line.strip()
        for line in help_output.splitlines()
        if line.strip().startswith("ep orgs ")
    ]

    assert len(examples) == 6
    for example in examples:
        result = CliRunner().invoke(app, shlex.split(example)[1:])
        assert result.exit_code == 0, (example, result.output)
