import csv
import json

import pytest
from click.testing import CliRunner

from edsl import Agent, AgentList, QuestionFreeText, Survey
from edsl.__main__ import app


def invoke(source, mapping, *flags):
    args = [
        "humanize",
        "check-contacts",
        str(source),
        "--delivery-map",
        str(mapping),
        *map(str, flags),
    ]
    run = CliRunner().invoke(app, args)
    return run.exit_code, json.loads(run.output)


@pytest.fixture
def mapping(tmp_path):
    path = tmp_path / "delivery.json"
    path.write_text('{"email":{"col_name":"inbox"}}')
    return path


def panel(*contacts):
    return AgentList(
        [
            Agent(
                name=f"{i:04}",
                traits={
                    "email": "decoy",
                    **({"inbox": address} if address is not None else {}),
                },
            )
            for i, address in enumerate(contacts, 1)
        ]
    )


@pytest.mark.parametrize("kind", ["Jobs", "AgentList"])
def test_saved_roster_uses_mapping_and_preserves_ids(tmp_path, mapping, kind):
    agents = panel(
        "office+a@example.org",
        "office+b@example.org",
        "team@example.org",
        None,
        " TEAM@example.org ",
        "",
        42,
    )
    source = tmp_path / "roster.ep"
    obj = (
        Survey([QuestionFreeText(question_name="q", question_text="Hello?")]).by(agents)
        if kind == "Jobs"
        else agents
    )
    obj.git.save(source, sync_coop=False)
    before = source.read_bytes()
    path = tmp_path / "issues.csv"
    code, envelope = invoke(source, mapping, "--output", path, "--unique-email")
    assert code == 5
    assert envelope["error"]["code"] == "CONTACT_ISSUES"
    summary = envelope["error"]["details"][0]
    assert (
        summary["clear"],
        summary["missing"],
        summary["invalid"],
        summary["shared_groups"],
        summary["ready"],
    ) == (2, 2, 1, 1, False)
    with path.open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert [(r["respondent_id"], r["issue"]) for r in rows] == [
        ("0003", "shared"),
        ("0004", "missing"),
        ("0005", "shared"),
        ("0006", "missing"),
        ("0007", "invalid"),
    ]
    assert rows[0]["shared_group"] == rows[2]["shared_group"] != ""
    assert "@" not in path.read_text() + json.dumps(envelope)
    assert source.read_bytes() == before


def test_sharing_is_optional_and_redacted(tmp_path, mapping):
    agents = AgentList(
        [
            Agent(name=n, traits={"inbox": "same@example.org"})
            for n in ("id@example.org", "=1+1")
        ]
    )
    source = tmp_path / "agents.json"
    source.write_text(json.dumps(agents.to_dict()))
    path = tmp_path / "report.csv"
    code, envelope = invoke(source, mapping, "--output", path)
    assert code == 0 and envelope["warnings"]
    assert envelope["data"]["ready"] and envelope["data"]["clear"] == 2
    assert envelope["data"]["issue_sample"][0]["respondent_id"] == ""
    assert "@" not in json.dumps(envelope) + path.read_text()
    assert "'=1+1" in path.read_text()
    assert invoke(source, mapping, "--unique-email")[0] == 5


def test_invalid_map_and_colliding_output_preserve_inputs(tmp_path, mapping):
    source = tmp_path / "agents.json"
    source.write_text(json.dumps(panel(None).to_dict()))
    inputs = {path: path.read_bytes() for path in (source, mapping)}
    for path in inputs:
        assert (
            invoke(source, mapping, "--output", path)[1]["error"]["code"]
            == "USAGE_ERROR"
        )
        assert path.read_bytes() == inputs[path]
    mapping.write_text('{"email":{"col_name":7}}')
    report = tmp_path / "report.csv"
    report.write_text("previous")
    assert (
        invoke(source, mapping, "--output", report)[1]["error"]["code"]
        == "INVALID_DELIVERY_MAP"
    )
    assert report.read_text() == "previous"


def test_empty_roster_is_not_ready(tmp_path, mapping):
    source = tmp_path / "empty.json"
    source.write_text(json.dumps(AgentList([]).to_dict()))
    code, envelope = invoke(source, mapping)
    assert code == 5 and envelope["error"]["details"][0]["respondents"] == 0


def test_bounded_sample_and_corrected_roster(tmp_path, mapping):
    source = tmp_path / "agents.json"
    path = tmp_path / "issues.csv"
    source.write_text(json.dumps(panel(*(["shared@example.org"] * 12)).to_dict()))
    args = (source, mapping, "--unique-email", "--output", path)
    code, envelope = invoke(*args)
    summary = envelope["error"]["details"][0]
    assert code == 5 and len(summary["issue_sample"]) == 10
    with path.open(newline="") as stream:
        assert len(list(csv.DictReader(stream))) == 12
    source.write_text(json.dumps(panel("unique@example.org").to_dict()))
    code, envelope = invoke(*args)
    assert code == 0 and envelope["data"]["clear"] == 1
    with path.open(newline="") as stream:
        assert list(csv.DictReader(stream)) == []


def test_private_report_avoids_alias_of_source(tmp_path, mapping):
    source = tmp_path / "agents.json"
    source.write_text(json.dumps(panel(None).to_dict()))
    path = tmp_path / "alias.csv"
    path.hardlink_to(source)
    assert (
        invoke(source, mapping, "--output", path)[1]["error"]["code"] == "USAGE_ERROR"
    )
    assert json.loads(source.read_text())["edsl_class_name"] == "AgentList"


def test_agents_entry_point_reads_the_same_roster(tmp_path, mapping):
    source = tmp_path / "agents.json"
    source.write_text(json.dumps(panel(None).to_dict()))
    result = CliRunner().invoke(
        app, ["agents", "check-contacts", str(source), "--delivery-map", str(mapping)]
    )
    assert (result.exit_code, json.loads(result.output)) == invoke(source, mapping)
    for group in ("agents", "humanize"):
        menu = CliRunner().invoke(app, [group])
        assert "check-contacts" in json.loads(menu.output)["data"]["commands"]


@pytest.mark.parametrize("unique", [False, True])
def test_malformed_text_is_invalid_before_duplicate_check(
    tmp_path, mapping, unique, monkeypatch
):
    import socket

    def offline(*args, **kwargs):
        raise AssertionError("The local format check attempted DNS resolution")

    monkeypatch.setattr(socket, "getaddrinfo", offline)
    src = tmp_path / "invitations.ep"
    panel(
        "Ask the coordinator",
        "Ask the coordinator",
        "evening@@example.org",
        "ac+1@example.org",
        "ac+2@example.org",
        " café@bücher.de ",
        "CAFÉ@BÜCHER.DE",
        "choir@rehearsal.test",
        '"two words"@example.org',
    ).git.save(src, sync_coop=False)
    dest = tmp_path / "flagged.csv"
    flags = ["--unique-email"] if unique else []
    code, env = invoke(src, mapping, "--output", dest, *flags)
    assert code == 5
    summary = env["error"]["details"][0]
    assert (
        summary["invalid"],
        summary["shared_groups"],
        summary["shared_respondents"],
    ) == (3, 1, 2)
    assert summary["clear"] == (4 if unique else 6)
    with dest.open(newline="") as stream:
        assert [r["issue"] for r in csv.DictReader(stream)] == ["invalid"] * 3 + [
            "shared"
        ] * 2
    assert "Ask the coordinator" not in dest.read_text() + json.dumps(env)


@pytest.mark.parametrize(
    "address, expected_code", [("call later", 5), ("solo@example.org", 0)]
)
def test_summary_only_avoids_individuals_and_saves_counts(
    tmp_path, mapping, address, expected_code
):
    src = tmp_path / "roster.json"
    src.write_text(
        json.dumps(
            AgentList([Agent(name="CHOIR-123", traits={"inbox": address})]).to_dict()
        )
    )
    dest = tmp_path / "slide.csv"
    code, env = invoke(src, mapping, "--summary-only", "--output", dest)
    assert code == expected_code
    summary = env["error"]["details"][0] if code else env["data"]
    assert "issue_sample" not in summary and summary["ready"] == (not code)
    with dest.open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == 1 and int(rows[0]["respondents"]) == 1
    assert int(rows[0]["invalid"]) == bool(code) and int(rows[0]["clear"]) == (not code)
    assert not ({"agent_index", "respondent_id", "shared_group"} & rows[0].keys())
    assert all(
        value not in json.dumps(env) + dest.read_text()
        for value in ("CHOIR-123", address)
    )
