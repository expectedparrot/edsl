import json
from pathlib import Path

from click.testing import CliRunner

import edsl.__main__ as cli_module

EVIDENCE = [
    "--source-title", "Acme profile",
    "--source-type", "web",
    "--url", "https://example.com/acme",
    "--retrieved-at", "2026-01-02",
]


def ep(*args: str, env: dict | None = None):
    result = CliRunner().invoke(cli_module.app, ["dossier", *args], env=env)
    return result, json.loads(result.output)


def test_build_record_correct_and_version_a_dossier(tmp_path: Path) -> None:
    root = str(tmp_path / "acme")
    env = {"EP_DOSSIER": root}
    _, created = ep("init", root, "--name", "Acme research")
    assert created["status"] == "ok"
    for args in (
        ["kind", "Company"],
        ["entity", "Company", "Acme"],
        ["question", "employees", "--for", "Company", "--type", "Int"],
    ):
        result, _ = ep(*args, env=env)
        assert result.exit_code == 0, result.output

    record = [
        "record", "--subject", "Acme", "--question", "employees", "--value", "12",
        "--valid-from", "2026-01-01", "--excerpt", "Acme has 12 employees.",
        "--idempotency-key", "acme-1", *EVIDENCE,
    ]
    _, first = ep(*record, env=env)
    _, retried = ep(*record, env=env)
    assert first["data"]["claim_id"] == retried["data"]["claim_id"]
    _, records = ep("records", "--kind", "Company", env=env)
    assert records["data"]["records"][0]["employees"] == 12

    archive = str(tmp_path / "acme.ep")
    _, packed = ep("pack", archive, "-m", "First pass", env=env)
    assert packed["data"]["message"] == "First pass"

    claim = first["data"]["claim_id"]
    result, _ = ep(
        "supersede", claim, "--value", "15", "--valid-from", "2026-06-01",
        "--reason", "Hired three", "--excerpt", "We are now 15 people.", *EVIDENCE,
        env=env,
    )
    assert result.exit_code == 0, result.output
    ep("pack", archive, "-m", "Acme grew", env=env)

    _, log = ep("log", archive)
    assert [v["message"] for v in log["data"]["versions"]] == ["Acme grew", "First pass"]
    old = str(tmp_path / "old")
    _, unpacked = ep("unpack", archive, old, "--ref", "HEAD~1")
    assert unpacked["status"] == "ok"
    _, old_records = ep("records", "--kind", "Company", "--path", old)
    assert old_records["data"]["records"][0]["employees"] == 12
    _, new_records = ep("records", "--kind", "Company", env=env)
    assert new_records["data"]["records"][0]["employees"] == 15


def test_errors_are_json_envelopes(tmp_path: Path) -> None:
    result, body = ep("status", "--path", str(tmp_path / "missing"))
    assert result.exit_code == 3
    assert body["error"]["code"] == "DOSSIER_NOT_FOUND"

    root = str(tmp_path / "acme")
    ep("init", root, "--name", "Acme")
    result, body = ep(
        "record", "--subject", "Nobody", "--question", "q", "--value", "1",
        "--valid-from", "2026-01-01", "--excerpt", "x", "--path", root, *EVIDENCE,
    )
    assert result.exit_code == 3
    assert body["error"]["code"] == "ENTITY_NOT_FOUND"


def test_agent_list_export(tmp_path: Path) -> None:
    root = str(tmp_path / "acme")
    env = {"EP_DOSSIER": root}
    ep("init", root, "--name", "Acme")
    ep("kind", "Company", env=env)
    ep("entity", "Company", "Acme", env=env)
    ep("question", "employees", "--for", "Company", "--type", "Int", env=env)
    ep(
        "record", "--subject", "Acme", "--question", "employees", "--value", "12",
        "--valid-from", "2026-01-01", "--excerpt", "Acme has 12 employees.", *EVIDENCE,
        env=env,
    )
    target = tmp_path / "agents.ep"
    result, _ = ep("export", "--format", "agent-list", "--kind", "Company", "-o", str(target), env=env)
    assert result.exit_code == 0, result.output

    from edsl import AgentList

    agents = AgentList.git.load(target, sync_coop=False)
    assert agents[0].traits["employees"] == 12
