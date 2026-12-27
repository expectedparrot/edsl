from unittest.mock import Mock

import pytest

from edsl.coop import Coop
from edsl.coop.exceptions import CoopSearchFiltersUnsupported


@pytest.mark.parametrize("supported", [False, True])
def test_list_checks_filters_before_consuming_rows(monkeypatch, supported):
    coop = Coop(api_key="test-key", interactive=False)
    payload = {"total_count": 0, "total_pages": 0, "objects": []}
    if supported:
        payload["search_filter_version"] = 1
    send = Mock(return_value=Mock(json=lambda: payload))
    monkeypatch.setattr(coop, "_send_server_request", send)
    monkeypatch.setattr(coop, "_resolve_server_response", Mock())
    filters = dict(search_text='"research burden" -pilot', ownership="mine", created_since="2026-01-01")
    if supported:
        assert coop.list(**filters).total_count == 0
    else:
        with pytest.raises(CoopSearchFiltersUnsupported):
            coop.list(**filters)
    assert send.call_args.kwargs["params"] == {"page": 1, "page_size": 10, "sort_ascending": False, **filters}


@pytest.mark.parametrize("acknowledged", [False, True])
def test_updated_sort_requires_explicit_confirmation(monkeypatch, acknowledged):
    coop = Coop(api_key="test-key", interactive=False)
    payload = {"objects": [], "total_count": 0, "total_pages": 0, "search_filter_version": 1}
    if acknowledged:
        payload["sort_by"] = "updated"
    send = Mock(return_value=Mock(json=lambda: payload))
    monkeypatch.setattr(coop, "_send_server_request", send)
    monkeypatch.setattr(coop, "_resolve_server_response", Mock())
    if acknowledged:
        assert coop.list(sort_by="updated", ownership="mine").total_count == 0
    else:
        with pytest.raises(CoopSearchFiltersUnsupported):
            coop.list(sort_by="updated", ownership="mine")
    assert send.call_args.kwargs["params"]["sort_by"] == "updated"


@pytest.mark.parametrize("acknowledged", [False, True])
def test_activity_filters_require_exact_server_confirmation(monkeypatch, acknowledged):
    coop = Coop(api_key="test-key", interactive=False)
    filters = {"min_stars": 0, "min_downloads": 2, "starred_by_me": True}
    payload = {"objects": [], "sort_by": "downloads", "search_filter_version": 1}
    if acknowledged:
        payload["activity_filters"] = filters
    send = Mock(return_value=Mock(json=lambda: payload))
    monkeypatch.setattr(coop, "_send_server_request", send)
    monkeypatch.setattr(coop, "_resolve_server_response", Mock())
    if acknowledged:
        coop.list(sort_by="downloads", **filters)
    else:
        with pytest.raises(CoopSearchFiltersUnsupported):
            coop.list(sort_by="downloads", **filters)
    assert send.call_args.kwargs["params"].items() >= filters.items()


@pytest.mark.parametrize("command", [["search"], ["objects", "search"]])
@pytest.mark.parametrize("obj_type,expected_type", [("survey", "survey"), ("PersonaList", "agent_list"), ("persona", "agent")])
def test_cli_forwards_activity_flags(monkeypatch, command, obj_type, expected_type):
    import json
    from click.testing import CliRunner
    from edsl.__main__ import app

    list_objects = Mock(return_value=[])
    monkeypatch.setattr(Coop, "list", list_objects)
    result = CliRunner().invoke(app, [*command, "--community", "--type", obj_type,
        "--starred-by-me", "--min-stars", "0", "--min-downloads", "4", "--sort-by", "downloads"])
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)["data"]
    assert data["min_stars"] == 0 and data["starred_by_me"] is True
    assert list_objects.call_args.kwargs == {
        "community": True, "object_type": expected_type, "starred_by_me": True, "min_stars": 0,
        "min_downloads": 4, "sort_by": "downloads", "page": 1, "page_size": 10,
    }

@pytest.mark.parametrize("order", [None, "created", "relevance"])
def test_cli_preserves_implicit_and_explicit_catalog_sort(monkeypatch, order):
    import json
    from click.testing import CliRunner
    from edsl.__main__ import app

    row = {"uuid": "catalog-id", "visibility": "private"}
    payload = {"objects": [row], "search_filter_version": 1}
    if order != "created":
        row["match_rank"] = 3
        payload["sort_by"] = "relevance"
    send = Mock(return_value=Mock(json=lambda: payload))
    monkeypatch.setattr(Coop, "_send_server_request", send)
    monkeypatch.setattr(Coop, "_resolve_server_response", Mock())
    args = ["search", "--text", "harbor commute"]
    if order is not None:
        args.extend(["--sort-by", order])
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 0, result.output
    params = send.call_args.kwargs["params"]
    if order is None:
        assert "sort_by" not in params
    else:
        assert params["sort_by"] == order
    assert json.loads(result.output)["data"]["objects"][0].get("match_rank") == row.get("match_rank")


@pytest.mark.parametrize("command", [["search"], ["objects", "search"]])
@pytest.mark.parametrize(
    "detail",
    [
        "The created_since filter must precede created_before.\nChoose an earlier start date.",
        [
            {"loc": ["query", "min_stars"], "msg": "Star threshold exceeds the server limit.", "type": "value_error"},
            {"loc": ["query", "min_downloads"], "msg": "Download threshold exceeds the server limit.", "type": "value_error"},
        ],
    ],
    ids=["message", "validation-list"],
)
def test_cli_preserves_server_search_validation_details(monkeypatch, command, detail):
    import json
    from click.testing import CliRunner
    from requests import Response
    from edsl.__main__ import app

    response = Response()
    response.status_code = 422
    response._content = json.dumps({"detail": detail}).encode()
    send = Mock(return_value=response)
    monkeypatch.setattr(Coop, "_send_server_request", send)

    reply = CliRunner().invoke(
        app, [*command, "--community", "--min-stars", "5", "--min-downloads", "10"]
    )
    assert reply.exit_code == 5, reply.output
    payload = json.loads(reply.stdout)
    assert payload["status"] == "error"
    assert payload["error"]["code"] == "VALIDATION_ERROR"
    assert payload["error"]["message"] == f"Coop rejected the search parameters. {detail}"
    assert "ep search --help" in payload["error"]["suggestion"]
    send.assert_called_once()


def test_session_search_includes_chats(monkeypatch):
    coop = Coop(api_key="test-key", url="http://coop.test", interactive=False)
    rows = [
        {"uuid": "c", "object_type": "research_agent_session", "description": "Chat", "is_chat": True},
        {"uuid": "s", "object_type": "research_agent_session", "description": "Saved", "is_chat": False},
    ]
    payload = {"objects": rows, "current_page": 1, "page_size": 2, "has_next": True, "includes_chats": True}
    send = Mock(return_value=Mock(json=lambda: payload))
    monkeypatch.setattr(coop, "_send_server_request", send)
    monkeypatch.setattr(coop, "_resolve_server_response", Mock())
    found = coop.list(object_type="research_agent_session", include_chats=True)
    assert send.call_args.kwargs["params"]["include_chats"] is True
    assert [(row["url"], row["is_chat"]) for row in found] == [
        ("http://coop.test/research-agent/sessions/c", True),
        ("http://coop.test/content/s", False),
    ]
    assert found.has_next is True


@pytest.mark.parametrize("flags,expected", [
    (["--sort-by", "stars"], {"sort_by": "stars"}),
    (["--min-downloads", "2"], {"min_downloads": 2}),
    (["--query", "tea", "--sort-by", "relevance"], {"search_query": "tea", "sort_by": "relevance"}),
])
def test_cli_searches_all_sessions_with_catalog_filters(monkeypatch, flags, expected):
    from click.testing import CliRunner
    from edsl.__main__ import app

    calls = []
    monkeypatch.setattr(Coop, "list", lambda self, **kwargs: calls.append(kwargs) or [])
    result = CliRunner().invoke(app, ["search", "--type", "research_agent_session", *flags])
    assert result.exit_code == 0, result.output
    assert calls[0].items() >= {"include_chats": True, **expected}.items()
