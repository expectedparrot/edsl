"""The self-contained HTML explorer export."""

import itertools
import json
import re
from datetime import date, timedelta
from pathlib import Path

import pytest
from click.testing import CliRunner

from edsl.__main__ import app
from edsl.knowledge import KnowledgeBase, KnowledgeBaseError

SOURCE = {
    "source_title": "Profile",
    "source_type": "web",
    "url": "https://example.test/profile",
    "retrieved_at": "2026-01-02",
}


def embedded(path: Path) -> dict:
    html = path.read_text(encoding="utf-8")
    match = re.search(r"const DATA=(.*?);\n", html)
    assert match, "explorer data not found"
    return json.loads(match.group(1).replace("<\\/", "</"))


@pytest.fixture
def people(tmp_path: Path) -> KnowledgeBase:
    ticks = itertools.count()
    # Each write is recorded one day after the last, starting 2026-01-01.
    knowledge = KnowledgeBase(
        "People",
        path=tmp_path / "people",
        clock=lambda: (date(2026, 1, 1) + timedelta(days=next(ticks))).isoformat()
        + "T00:00:00Z",
    )
    knowledge.kind("Company")
    knowledge.kind("Person")
    knowledge.entity("Company", "Acme", entity_id="ent_acme")
    knowledge.entity("Company", "Beta", entity_id="ent_beta")
    knowledge.entity("Person", "Ada", entity_id="ent_ada")
    knowledge.question("employer", "Person", "Ref[Company]")
    knowledge.question("motto", "Person", "String")
    acme = knowledge.record(
        "Ada",
        "employer",
        "Acme",
        valid_from="2025-01-01",
        excerpt="Ada works at Acme.",
        **SOURCE,
    )["claim_id"]
    knowledge.end_claim_validity(acme, "2026-01-01", "Left Acme")
    knowledge.record(
        "Ada",
        "employer",
        "Beta",
        valid_from="2026-01-01",
        excerpt="Ada joined Beta.",
        **SOURCE,
    )
    knowledge.record(
        "Ada",
        "motto",
        "</script><script>alert(1)</script>",
        valid_from="2026-01-01",
        excerpt="Ada's motto is </script><script>alert(1)</script>.",
        **SOURCE,
    )
    return knowledge


def cell(data: dict, kind: str, name: str, question: str) -> dict:
    table = next(t for t in data["tables"] if t["entity_kind"] == kind)
    return next(r for r in table["rows"] if r["name"] == name)["cells"][question]


def test_explorer_embeds_values_and_evidence(people, tmp_path: Path) -> None:
    path = people.to_html(tmp_path / "people.html")
    html = path.read_text(encoding="utf-8")
    assert "<title>Knowledge base explorer</title>" in html
    # A value can never close the data script early.
    assert html.count("</script>") == 1
    data = embedded(path)
    assert [t["entity_kind"] for t in data["tables"]] == ["Company", "Person"]
    employer = cell(data, "Person", "Ada", "employer")
    assert employer["state"] == "Answered"
    assert employer["claim_references"] == [[{"entity_id": "ent_beta", "name": "Beta"}]]
    assert [item["excerpt"] for item in employer["lineage"]] == ["Ada joined Beta."]
    assert cell(data, "Person", "Ada", "motto")["value"].startswith("</script>")
    assert data["overview"]["as_of"]["valid_at"] is not None


def test_explorer_dates(people, tmp_path: Path) -> None:
    past = embedded(people.to_html(tmp_path / "past.html", valid_at="2025-06-01"))
    assert (
        cell(past, "Person", "Ada", "employer")["claim_references"][0][0]["name"]
        == "Acme"
    )

    every = embedded(people.to_html(tmp_path / "every.html", valid_at=None))
    names = [
        g[0]["name"]
        for g in cell(every, "Person", "Ada", "employer")["claim_references"]
    ]
    assert names == ["Acme", "Beta"]

    # As the knowledge base stood after its first claim: one employer, a shorter history.
    early = embedded(
        people.to_html(
            tmp_path / "early.html", valid_at=None, known_at="2026-01-09T12:00:00Z"
        )
    )
    assert len(early["events"]) < len(every["events"])
    early_names = [
        g[0]["name"]
        for g in cell(early, "Person", "Ada", "employer")["claim_references"]
    ]
    assert early_names == ["Acme"]
    assert all(e["recorded_at"] <= "2026-01-09T12:00:00Z" for e in early["events"])


def test_explorer_one_kind_and_unknown_kind(people, tmp_path: Path) -> None:
    data = embedded(people.to_html(tmp_path / "people.html", kind="Person"))
    assert [t["entity_kind"] for t in data["tables"]] == ["Person"]
    with pytest.raises(KnowledgeBaseError) as caught:
        people.to_html(tmp_path / "nope.html", kind="Planet")
    assert caught.value.code == "entity_kind_not_found"


def test_cli_html_export(people, tmp_path: Path) -> None:
    output = tmp_path / "cli.html"
    result = CliRunner().invoke(
        app,
        [
            "knowledge",
            "export",
            "--format",
            "html",
            "--output",
            str(output),
            "--valid-at",
            "2025-06-01",
            "--path",
            str(people.path),
        ],
    )
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["data"]["format"] == "html"
    data = embedded(output)
    assert data["overview"]["as_of"]["valid_at"] == "2025-06-01"
    assert (
        cell(data, "Person", "Ada", "employer")["claim_references"][0][0]["name"]
        == "Acme"
    )
