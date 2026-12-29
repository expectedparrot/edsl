"""A knowledge base kept as one .ep file: commands read and write it directly, and
evidence can carry a copy of its source."""

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from edsl.__main__ import app
from edsl.knowledge import KnowledgeBase, KnowledgeBaseError
from edsl.knowledge.ledger.artifacts import ArtifactStore

PAGE = b"<html><body>Acme has 12 employees.</body></html>"
EVIDENCE = [
    "--source-title",
    "Acme site",
    "--source-type",
    "web",
    "--url",
    "https://acme.test",
    "--retrieved-at",
    "2026-12-20",
    "--excerpt",
    "Acme has 12 employees.",
]


def ep(*args: str) -> dict:
    result = CliRunner().invoke(app, ["knowledge", *args])
    assert result.exit_code == 0, result.output
    return json.loads(result.output)["data"]


def test_snapshot_is_kept_with_evidence(tmp_path: Path) -> None:
    d = KnowledgeBase("Acme", path=tmp_path / "acme")
    evidence = d.capture_evidence(
        source_title="Acme site",
        source_type="web",
        url="https://acme.test",
        retrieved_at="2026-12-20",
        excerpt="Acme has 12 employees.",
        snapshot=PAGE,
        snapshot_media_type="text/html",
    )["evidence_id"]
    assert d.snapshot(evidence) == PAGE
    capture = d.evidence(evidence_ids=[evidence])[0]["capture"]["snapshot"]
    assert capture["size"] == len(PAGE) and capture["media_type"] == "text/html"

    # It travels in the .ep file.
    d.git.save(tmp_path / "acme.ep", "first", sync_coop=False)
    assert (
        KnowledgeBase.git.load(tmp_path / "acme.ep", sync_coop=False).snapshot(evidence)
        == PAGE
    )

    bare = d.capture_evidence(
        source_title="Note",
        source_type="other",
        url="https://acme.test/note",
        retrieved_at="2026-12-20",
        excerpt="No copy.",
    )["evidence_id"]
    with pytest.raises(KnowledgeBaseError) as caught:
        d.snapshot(bare)
    assert caught.value.code == "snapshot_not_found"


def test_doctor_fails_when_a_snapshot_is_missing(tmp_path: Path) -> None:
    d = KnowledgeBase("Acme", path=tmp_path / "acme")
    evidence = d.capture_evidence(
        source_title="Acme site",
        source_type="web",
        url="https://acme.test",
        retrieved_at="2026-12-20",
        excerpt="x",
        snapshot=PAGE,
    )["evidence_id"]
    digest = d.evidence(evidence_ids=[evidence])[0]["capture"]["snapshot"]["digest"]
    ArtifactStore(d.path)._path(digest.removeprefix("sha256:")).unlink()
    with pytest.raises(KnowledgeBaseError) as caught:
        d.doctor()
    assert caught.value.code == "artifact_missing"


def test_cli_works_on_an_ep_file(tmp_path: Path) -> None:
    archive = str(tmp_path / "acme.ep")
    page = tmp_path / "page.html"
    page.write_bytes(PAGE)
    ep("init", archive, "--name", "Acme")
    ep("kind", "Company", "-p", archive)
    ep("entity", "Company", "Acme", "-p", archive)
    ep("question", "employees", "--for", "Company", "--type", "Int", "-p", archive)
    recorded = ep(
        "record",
        "--subject",
        "Acme",
        "--question",
        "employees",
        "--value",
        "12",
        "--valid-from",
        "2026-01-01",
        *EVIDENCE,
        "--snapshot",
        str(page),
        "-p",
        archive,
    )
    assert recorded["saved"][0]["path"] == archive

    assert (
        ep("records", "--kind", "Company", "-p", archive)["records"][0]["employees"]
        == 12
    )
    back = tmp_path / "back.html"
    ep("snapshot", recorded["evidence_id"], "-o", str(back), "-p", archive)
    assert back.read_bytes() == PAGE

    messages = [v["message"] for v in ep("log", archive)["versions"]]
    assert messages[0] == "ep knowledge record" and len(messages) == 5
    # A read adds no version.
    ep("conflicts", "-p", archive)
    assert len(ep("log", archive)["versions"]) == 5


def test_a_failed_write_leaves_the_ep_file_alone(tmp_path: Path) -> None:
    archive = str(tmp_path / "acme.ep")
    ep("init", archive, "--name", "Acme")
    before = Path(archive).read_bytes()
    result = CliRunner().invoke(
        app,
        [
            "knowledge",
            "record",
            "--subject",
            "Nobody",
            "--question",
            "employees",
            "--value",
            "1",
            "--valid-from",
            "2026-01-01",
            *EVIDENCE,
            "-p",
            archive,
        ],
    )
    assert result.exit_code != 0
    assert Path(archive).read_bytes() == before


def test_rejected_claim_snapshot_stays_out_of_directory_and_package(tmp_path):
    root = tmp_path / "acme"
    kb = KnowledgeBase("Acme", path=root)
    kb.kind("Company")
    kb.entity("Company", "Acme")
    kb.question("employees", "Company", "Int")
    source = tmp_path / "rejected.html"
    source.write_bytes(PAGE)
    result = CliRunner().invoke(
        app,
        [
            "knowledge", "record", "--path", str(root), "--subject", "Acme",
            "--question", "employees", "--value", "invalid", "--valid-from",
            "2026-01-01", *EVIDENCE, "--snapshot", str(source),
        ],
    )
    assert result.exit_code != 0
    assert json.loads(result.output)["error"]["code"] == "VALUE_TYPE_ERROR"
    assert not kb.evidence()
    assert not kb.to_dict()["artifacts"]
    archive = tmp_path / "acme.ep"
    ep("pack", str(archive), "-m", "After rejection", "--path", str(root))
    assert not KnowledgeBase.git.load(archive, sync_coop=False).to_dict()["artifacts"]


def test_conflicting_retry_does_not_store_a_second_snapshot(tmp_path):
    kb = KnowledgeBase("Acme", path=tmp_path / "acme")
    evidence = dict(
        source_title="Acme", source_type="web", url="https://example.com",
        retrieved_at="2026-01-01", excerpt="Acme", idempotency_key="acme",
    )
    saved = kb.capture_evidence(**evidence, snapshot=PAGE)
    with pytest.raises(KnowledgeBaseError, match="another request"):
        kb.capture_evidence(**evidence, snapshot=b"rejected source")
    assert kb.snapshot(saved["evidence_id"]) == PAGE
    assert len(kb.to_dict()["artifacts"]) == 1
