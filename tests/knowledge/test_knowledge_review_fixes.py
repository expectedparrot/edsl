"""Value checks, competing values, aliases, merges, and safe packing."""

import gc
import io
import os
import subprocess
import tarfile
from pathlib import Path

import pytest

from edsl.knowledge import KnowledgeBase, KnowledgeBaseError
from edsl.knowledge.knowledge_base_git import _extract_ref, ledger_files
from edsl.knowledge.ledger.ledger import _is_ledger_id
from edsl.knowledge.ledger.ledger_values import check_value

SOURCE = {
    "source_title": "Profile",
    "source_type": "web",
    "url": "https://example.test/profile",
    "retrieved_at": "2026-01-02",
}


def write(knowledge, subject, question, value, excerpt, valid_from="2026-01-01"):
    return knowledge.record(
        subject, question, value, valid_from=valid_from, excerpt=excerpt, **SOURCE
    )["claim_id"]


@pytest.fixture
def people(tmp_path: Path) -> KnowledgeBase:
    knowledge = KnowledgeBase("People", path=tmp_path / "people")
    knowledge.kind("Company")
    knowledge.kind("Person")
    knowledge.entity("Company", "Acme", entity_id="ent_acme")
    knowledge.entity("Company", "Beta", entity_id="ent_beta")
    knowledge.entity("Person", "Ada", entity_id="ent_ada")
    knowledge.question("employees", "Company", "Int")
    knowledge.question("employer", "Person", "Ref[Company]")
    knowledge.question("boards", "Person", "Ref[Company]", cardinality="many")
    return knowledge


@pytest.mark.parametrize(
    ("question", "value", "code"),
    [
        ("employees", "lots", "value_type_error"),
        ("employees", True, "value_type_error"),
        ("employer", "ent_nope", "entity_not_found"),
        ("employer", "ent_ada", "entity_not_found"),  # a Person, not a Company
        ("employer", ["ent_acme", "ent_beta"], "cardinality_mismatch"),
        ("boards", [], "value_type_error"),
    ],
)
def test_claim_values_are_checked_on_write(people, question, value, code) -> None:
    subject = "Acme" if question == "employees" else "Ada"
    with pytest.raises(KnowledgeBaseError) as caught:
        write(people, subject, question, value, "x")
    assert caught.value.code == code
    assert people.claims() == []


def test_wrong_kind_reference_is_rejected_by_the_ledger(people) -> None:
    evidence = people.capture_evidence(excerpt="x", **SOURCE)["evidence_id"]
    with pytest.raises(KnowledgeBaseError, match="cannot refer to ent_ada, a Person"):
        people.assert_claim(
            "ent_ada",
            people.question_id("employer"),
            "ent_ada",
            valid_from="2026-01-01",
            evidence_ids=[evidence],
        )


def test_references_accept_names_and_show_names(people) -> None:
    write(people, "Ada", "employer", "acme", "Ada works at Acme.")
    write(people, "Ada", "boards", ["Acme", "Beta"], "Ada sits on two boards.")
    record = people.records("Person")[0]
    assert record["employer"] == "Acme"
    assert record["boards"] == ["Acme", "Beta"]


@pytest.mark.parametrize(
    ("value_type", "value"),
    [
        ("Date", "2026-02-30"),
        ("URL", "example.com"),
        ("Probability", 1.5),
        ("Enum[a, b]", "c"),
        ("Interval[Date]", {"start": "2026-02-01", "end": "2026-01-01"}),
        ("Mystery", 1),
    ],
)
def test_value_types(value_type, value) -> None:
    with pytest.raises(KnowledgeBaseError):
        check_value(value_type, value)


def test_competing_values_are_conflicts_until_resolved(people) -> None:
    write(people, "Ada", "employer", "Acme", "Ada works at Acme.")
    beta = write(people, "Ada", "employer", "Beta", "Ada works at Beta.")
    assert people.records("Person")[0]["employer"] == ["Acme", "Beta"]
    assert [c["conflict_type"] for c in people.conflicts()] == ["competing_values"]
    assert people.doctor()["clean"] is False

    people.retract_claim(beta, "Wrong person")
    assert people.conflicts() == []
    assert people.records("Person")[0]["employer"] == "Acme"


def test_values_in_different_periods_do_not_compete(people) -> None:
    acme = write(people, "Ada", "employer", "Acme", "Ada works at Acme.", "2025-01-01")
    people.end_claim_validity(acme, "2026-01-01", "Left")
    write(people, "Ada", "employer", "Beta", "Ada joined Beta.", "2026-01-01")
    write(people, "Acme", "employees", 12, "Acme has 12 employees.")
    write(
        people, "Acme", "employees", 12, "Acme employs 12 people."
    )  # agreeing sources
    assert people.conflicts(conflict_type="competing_values") == []


def test_aliases_and_merges_resolve(people) -> None:
    people.add_entity_alias("ent_acme", "ACME Inc")
    assert people.entity_id("acme  inc", kind="Company") == "ent_acme"

    people.entity("Company", "Acme Corporation", entity_id="ent_dup")
    write(people, "ent_dup", "employees", 40, "Acme Corporation has 40 employees.")
    write(people, "Ada", "employer", "ent_dup", "Ada works at Acme Corporation.")
    people.merge_entities("ent_dup", "ent_acme", "Same company")

    companies = {r["entity_name"]: r["employees"] for r in people.records("Company")}
    assert companies == {"Acme": 40, "Beta": None}
    assert people.records("Person")[0]["employer"] == "Acme"
    assert people.entity_id("Acme Corporation", kind="Company") == "ent_acme"


def test_reserved_and_duplicate_column_names(people, tmp_path: Path) -> None:
    with pytest.raises(KnowledgeBaseError) as caught:
        people.question("entity_name", "Company", "String")
    assert caught.value.code == "reserved_question_name"

    people.question("employees", "Company", "Int", question_id="q_employees_again")
    with pytest.raises(KnowledgeBaseError) as caught:
        people.records("Company")
    assert caught.value.code == "ambiguous_export_column"


def test_transaction_ids_cannot_name_paths() -> None:
    assert _is_ledger_id("txn_01ARZ3NDEKTSV4RRFFQ69G5FAV", "txn")
    assert not _is_ledger_id("txn_../../../../../escape.json", "txn")
    assert not _is_ledger_id("txn_01ARZ3NDEKTSV4RRFFQ69G5FA/", "txn")


@pytest.mark.skipif(os.name == "nt", reason="symlinks need privileges on Windows")
def test_packing_refuses_symlinks(people, tmp_path: Path) -> None:
    secret = tmp_path / "credentials"
    secret.write_text("key")
    artifacts = people.path / "artifacts"
    artifacts.mkdir(exist_ok=True)
    (artifacts / "copied").symlink_to(secret)
    with pytest.raises(ValueError, match="symbolic link"):
        ledger_files(people.path)
    with pytest.raises(ValueError, match="symbolic link"):
        people.git.save(tmp_path / "people.ep", "First", sync_coop=False)


@pytest.mark.parametrize(
    "name",
    ["ledger/C:\\target.txt", "ledger/..\\..\\target.txt", "ledger/../../x", "/tmp/x"],
)
def test_unpacking_refuses_unsafe_names(tmp_path: Path, monkeypatch, name) -> None:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        info = tarfile.TarInfo(name)
        info.size = 1
        archive.addfile(info, io.BytesIO(b"x"))

    def fake_archive(*_args, **_kwargs):
        return subprocess.CompletedProcess([], 0, buffer.getvalue(), b"")

    monkeypatch.setattr("edsl.knowledge.knowledge_base_git.subprocess.run", fake_archive)
    destination = tmp_path / "out"
    destination.mkdir()
    with pytest.raises(ValueError, match="Unsafe path"):
        _extract_ref(tmp_path, "HEAD", destination)
    assert list(destination.iterdir()) == []


def test_loaded_knowledge_bases_clean_up_after_themselves(people, tmp_path: Path) -> None:
    archive = tmp_path / "people.ep"
    people.git.save(archive, "First", sync_coop=False)

    loaded = KnowledgeBase.git.load(archive)
    folder = loaded._owned_tempdir
    assert folder.exists() and loaded.counts()["entities"] == 3
    del loaded
    gc.collect()
    assert not folder.exists()

    # Restoring in place moves cleanup onto the instance, so the folder it now
    # uses survives the temporary loaded copy.
    people.entity("Company", "Gamma")
    people.git.save(archive, "Second", sync_coop=False)
    people.git.restore("HEAD~1")
    gc.collect()
    assert people._owned_tempdir.exists()
    assert people.counts()["entities"] == 3


def test_rerunning_definitions_writes_nothing(tmp_path):
    from edsl.knowledge import KnowledgeBase

    def build(d):
        d.kind("Company")
        d.entity("Company", "Acme", entity_id="ent_acme")
        d.question("revenue", "Company", "Int", label="Revenue")

    d = KnowledgeBase("Rerun", path=tmp_path / "rerun")
    build(d)
    before = len(d._db.repository.ordered())
    build(d)
    assert len(d._db.repository.ordered()) == before
    assert d.question_id("revenue", kind="Company")
    # A different definition of the same name is still recorded.
    d.question("revenue", "Company", "Float", label="Revenue")
    assert len(d._db.repository.ordered()) == before + 1


def test_quantity_list_normalizes_each_amount(people):
    people.question("payments", "Person", "Quantity[USD]", cardinality="many")
    values = [12, {"amount": 15, "currency": "USD"}, {"value": 20.5, "unit": "USD"}]
    write(people, "Ada", "payments", values, "Payments of $12, $15 and $20.50")
    assert people.claims()[0]["value"] == [12, 15, 20.5]
    for bad in ([], 12, [12, {"amount": 5, "currency": "EUR"}], [True], [[12]]):
        with pytest.raises(KnowledgeBaseError):
            write(people, "Ada", "payments", bad, "Invalid payment")
    assert len(people.claims()) == 1
