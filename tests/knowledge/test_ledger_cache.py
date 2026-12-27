"""Writes parse only new transaction files; validate() still re-verifies all of them."""

from pathlib import Path

import pytest

from edsl.knowledge import KnowledgeBase, KnowledgeBaseError
from edsl.knowledge.ledger import ledger


def build(tmp_path: Path) -> KnowledgeBase:
    d = KnowledgeBase("Cache", path=tmp_path / "cache")
    d.kind("Company")
    for index in range(20):
        d.entity("Company", f"Company {index}", entity_id=f"ent_c{index}")
    return d


def count_loads(monkeypatch) -> list[Path]:
    loaded: list[Path] = []
    original = ledger.Transaction.load.__func__

    def spy(cls, path, *, verify=True):
        loaded.append(Path(path))
        return original(cls, path, verify=verify)

    monkeypatch.setattr(ledger.Transaction, "load", classmethod(spy))
    return loaded


def test_a_write_parses_only_new_files(tmp_path: Path, monkeypatch) -> None:
    d = build(tmp_path)
    total = len(d.db.repository.transaction_paths())
    loaded = count_loads(monkeypatch)
    d.entity("Company", "New", entity_id="ent_new")
    d.entity("Company", "New", entity_id="ent_new")  # idempotent rerun
    assert len(loaded) <= 1, f"re-read {len(loaded)} of {total} files"


def test_new_files_from_another_writer_are_seen(tmp_path: Path) -> None:
    d = build(tmp_path)
    before = len(d.db.repository.transactions())
    other = KnowledgeBase.open(tmp_path / "cache")
    other.entity("Company", "Elsewhere", entity_id="ent_elsewhere")
    assert len(d.db.repository.transactions()) == before + 1
    assert any(e["entity_id"] == "ent_elsewhere" for e in d.db.entities(kind="Company"))


def test_validate_rereads_files_from_disk(tmp_path: Path) -> None:
    d = build(tmp_path)
    repository = d.db.repository
    repository.transactions()  # warm the cache
    path = repository.transaction_paths()[-1]
    path.write_bytes(path.read_bytes().replace(b"Company 19", b"Company XX"))
    with pytest.raises(KnowledgeBaseError):
        repository.validate()
