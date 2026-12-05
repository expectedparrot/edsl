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
def test_cli_forwards_activity_flags(monkeypatch, command):
    import json
    from click.testing import CliRunner
    from edsl.__main__ import app

    list_objects = Mock(return_value=[])
    monkeypatch.setattr(Coop, "list", list_objects)
    result = CliRunner().invoke(app, [*command, "--community", "--type", "survey",
        "--starred-by-me", "--min-stars", "0", "--min-downloads", "4", "--sort-by", "downloads"])
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)["data"]
    assert data["min_stars"] == 0 and data["starred_by_me"] is True
    assert list_objects.call_args.kwargs == {
        "community": True, "object_type": "survey", "starred_by_me": True, "min_stars": 0,
        "min_downloads": 4, "sort_by": "downloads", "page": 1, "page_size": 10,
    }
