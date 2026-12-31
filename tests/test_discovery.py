import importlib
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from click.testing import CliRunner

from edsl.__main__ import app
from edsl.cli_commands import discovery

BOOK = "4ef6d861-bc58-49f3-a40d-4302ac6a58df"


def run(*args):
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 0, (result.output, result.exception)
    return json.loads(result.stdout)


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(discovery, "_config_path", lambda: tmp_path / "settings.json")
    monkeypatch.setattr(discovery, "user_cache_path", lambda _: tmp_path / "cache")
    coop = MagicMock(has_api_key=True, api_url="example.test", api_key="first")
    coop.list.return_value = []
    coop.pull.return_value = [
        SimpleNamespace(object_uuid=BOOK, object_type="prompt"),
        SimpleNamespace(object_uuid="skip", object_type="survey"),
    ]
    coop.get_metadata.return_value = {
        "uuid": BOOK,
        "object_type": "prompt",
        "owner_username": "lab",
        "alias": "message-test",
        "description": "Review competing campaign messages",
    }
    monkeypatch.setattr(
        importlib.import_module("edsl.coop"), "Coop", lambda **kwargs: coop
    )
    return coop


def test_config_replacement_one_off_clear_and_reset(client):
    default = run("search-sources")["data"]
    assert default["collections"] == ["johnjhorton/research-agent"]
    assert default["using_default"]
    settings = run(
        "search-sources", "--collection", "lab/tools", "--playbook", "lab/message-test"
    )["data"]
    assert not settings["using_default"]
    result = run(
        "search", "campaign messages", "--kind", "playbook", "--playbook", BOOK
    )
    assert result["data"]["sources"] == {"collections": [], "playbooks": [BOOK]}
    assert not result["warnings"], result["warnings"]
    assert (
        result["data"]["results"][0]["next_command"]
        == "ep playbooks show lab/message-test"
    )
    assert run("search-sources")["data"] == settings
    assert run("search-sources", "--clear")["data"]["collections"] == []
    assert not run("search", "campaign", "--kind", "playbook")["data"]["results"]
    assert run("search-sources", "--reset")["data"] == default


def test_collection_cache_isolated_per_account_and_skips_non_prompts(client):
    args = ["search", "campaign", "--collection", "lab/methods", "--kind", "playbook"]
    assert run(*args)["data"]["results"][0]["uuid"] == BOOK
    assert run(*args)["warnings"] == []
    client.get_metadata.assert_called_once_with(BOOK)
    client.api_key = "second"
    run(*args)
    run(*args, "--refresh")
    assert client.pull.call_count == 3


def test_inaccessible_member_and_source_leave_other_results(client):
    client.pull.return_value.append(
        SimpleNamespace(object_uuid="missing", object_type="prompt")
    )
    row = client.get_metadata.return_value

    def metadata(key):
        if key == BOOK:
            return row
        raise ValueError("inaccessible")

    client.get_metadata.side_effect = metadata
    args = [
        "search",
        "campaign",
        "--kind",
        "playbook",
        "--collection",
        "lab/collection",
        "--playbook",
        "lab/missing",
    ]
    result = run(*args)
    assert len(result["data"]["results"]) == 1
    assert len(result["warnings"]) == 2
    run(*args)
    assert client.pull.call_count == 2  # retry an incomplete catalog


def test_offline_and_unknown_query(client):
    client.has_api_key = False
    result = run("search", "conjoint")
    assert result["data"]["results"][0]["name"] == "Green"
    assert result["warnings"]
    assert not run("search", "kfjywealu", "--kind", "package")["data"]["results"]
    client.list.assert_not_called()


def test_saved_objects_scopes_dedup_and_exact_name(client):
    survey = dict(
        client.get_metadata.return_value, alias="my-survey", object_type="survey"
    )
    client.get_metadata.return_value = survey
    client.list.return_value = [survey]
    result = run("search", "lab/my-survey", "--kind", "object", "--community")
    assert [r["name"] for r in result["data"]["results"]] == ["my-survey"]
    assert (
        result["data"]["results"][0]["next_command"]
        == f"ep inspect {BOOK} --type survey"
    )
    assert [c.kwargs["community"] for c in client.list.call_args_list] == [False, True]


def test_legacy_object_modes_and_no_silent_filter_loss(client):
    args = ["--query", "pilot", "--type", "survey", "--page", "2", "--page_size", "3"]
    old = run("objects", "search", *args)
    assert run("search", *args) == old
    assert "objects" in old["data"] and "results" not in old["data"]
    assert run("search")["data"]["query"] is None
    for bad in (
        ["search", "pilot", "--type", "survey"],
        ["search", "--kind", "playbook"],
        ["search-sources", "--reset", "--collection", "bad/alias"],
    ):
        assert CliRunner().invoke(app, bad).exit_code == 2


def test_inspect_command_for_collection_hit(client):
    from edsl.collections import Collection

    collection = Collection("Methods", purpose="Design studies")
    collection.add("prompt", BOOK)
    client.get_metadata.return_value = dict(
        client.get_metadata.return_value, alias="methods", object_type="collection"
    )
    client.pull.return_value = collection
    hit = run("search", "lab/methods", "--kind", "object")["data"]["results"][0]
    inspected = run(*hit["next_command"].split()[1:])["data"]
    assert inspected["name"] == "Methods"
    assert inspected["sample"][0]["object_uuid"] == BOOK


def test_short_skill_name_outranks_incidental_package_mentions(client):
    client.has_api_key = False
    hits = run("search", "survey")["data"]["results"]
    assert hits[0]["name"] == "edsl-surveys"
    assert hits[0]["next_command"] == "ep skills show edsl-surveys --reference SKILL.md"


def test_skill_content_links_to_matching_reference(client):
    client.has_api_key = False
    hits = run("search", "appointment_booking", "--kind", "skill")["data"]["results"]
    command = hits[0]["next_command"]
    assert command == "ep skills show edsl-shared-state --reference references/cli.md"
    result = CliRunner().invoke(app, command.split()[1:])
    assert result.exit_code == 0
    assert "appointment_booking" in result.stdout


def test_example_collection_routes_to_matching_playbooks(client):
    from pathlib import Path
    from uuid import NAMESPACE_URL, uuid5

    base = Path(__file__).resolve().parents[1] / "example_playbook_collection"
    catalog = json.loads((base / "collection.json").read_text())["items"]
    metadata = {}
    for item in catalog:
        alias = item["alias"]
        uid = str(uuid5(NAMESPACE_URL, alias))
        assert uid not in metadata
        assert (base / item["file"]).read_text().splitlines()[0] == "# " + item["title"]
        metadata[uid] = {
            "uuid": uid,
            "object_type": "prompt",
            "owner_username": "lab",
            "alias": alias,
            "description": item["description"],
        }
    client.pull.return_value = [
        SimpleNamespace(object_uuid=uid, object_type="prompt") for uid in metadata
    ]
    client.get_metadata.side_effect = metadata.__getitem__
    for query, expected in [
        ("stakeholder interviews", "stakeholder-interviews"),
        ("fishbone diagram", "root-cause-analysis"),
        ("strategic scenarios", "strategic-scenarios"),
        ("premortem", "premortem"),
        ("competing hypotheses", "competing-hypotheses"),
        ("morphological analysis", "product-design-space"),
        ("product comparison", "weighted-decision"),
        ("reference class forecasting", "reference-class-forecasting"),
        ("brand mentions", "ai-answer-visibility"),
        ("contact follow up", "contact-follow-up"),
    ]:
        result = run("search", query, "--collection", "lab/methods", "--kind", "playbook")
        assert not result["warnings"]
        first = result["data"]["results"][0]
        assert first["name"] == expected
        assert first["next_command"] == f"ep playbooks show lab/{expected}"


def test_replaced_playbooks_do_not_surface_as_packages(client):
    for retired in (
        "Bower", "Ishikawa", "Kahn", "Premortem", "Langley",
        "Zwicky", "Golden", "Flyvbjerg", "Aivis", "Niles",
    ):
        packages = run("search", retired, "--kind", "package")
        assert packages["status"] == "ok" and not packages["warnings"]
        names = {hit["name"].casefold() for hit in packages["data"]["results"]}
        assert retired.casefold() not in names
