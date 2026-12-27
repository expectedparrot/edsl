import shutil
from pathlib import Path

import pytest

from edsl import KnowledgeBase
from edsl.knowledge import KnowledgeBaseError

EVIDENCE = {
    "source_title": "Acme profile",
    "source_type": "web",
    "url": "https://example.com/acme",
    "retrieved_at": "2026-01-02",
    "excerpt": "Acme has 12 employees.",
}


def make(path: Path | None = None) -> KnowledgeBase:
    knowledge = KnowledgeBase("Acme research", path=path)
    knowledge.kind("Company")
    knowledge.entity("Company", "Acme")
    knowledge.question("employees", "Company", "Int", label="Employees")
    knowledge.record("Acme", "employees", 12, valid_from="2026-01-01", **EVIDENCE)
    return knowledge


def test_names_resolve_and_records_show_current_values(tmp_path: Path) -> None:
    knowledge = make(tmp_path / "acme")

    assert knowledge.counts() == {
        "kinds": 1,
        "entities": 1,
        "questions": 1,
        "evidence": 1,
        "claims": 1,
    }
    assert knowledge.records("Company") == [
        {"entity_id": knowledge.entity_id("Acme"), "entity_name": "Acme", "employees": 12}
    ]
    assert str(knowledge) == "KnowledgeBase('Acme research', 1 entities, 1 claims)"


def test_reopening_a_directory_finds_the_same_knowledge_base(tmp_path: Path) -> None:
    make(tmp_path / "acme")
    reopened = KnowledgeBase.open(tmp_path / "acme")
    assert reopened.records("Company")[0]["employees"] == 12


def test_missing_knowledge_and_unknown_names_are_clear_errors(tmp_path: Path) -> None:
    with pytest.raises(KnowledgeBaseError) as missing:
        KnowledgeBase.open(tmp_path / "nowhere")
    assert missing.value.code == "knowledge_not_found"

    knowledge = make(tmp_path / "acme")
    with pytest.raises(KnowledgeBaseError) as unknown:
        knowledge.record("Nobody", "employees", 1, valid_from="2026-01-01", **EVIDENCE)
    assert unknown.value.code == "entity_not_found"

    knowledge.entity("Company", "Acme")
    with pytest.raises(KnowledgeBaseError) as ambiguous:
        knowledge.entity_id("Acme")
    assert ambiguous.value.code == "ambiguous_entity"


def test_superseding_keeps_history(tmp_path: Path) -> None:
    knowledge = make(tmp_path / "acme")
    claim = knowledge.claims()[0]["claim_id"]
    evidence = knowledge.capture_evidence(
        source_title="Hiring post",
        source_type="web",
        url="https://example.com/jobs",
        retrieved_at="2026-06-02",
        excerpt="We are now 15 people.",
    )["evidence_id"]
    knowledge.supersede_claim(
        claim, 15, valid_from="2026-06-01", evidence_ids=[evidence], reason="Hired three"
    )

    assert knowledge.records("Company")[0]["employees"] == 15
    assert len(knowledge.claims(include_closed=True)) == 2


def test_to_dict_round_trip_checks_digests(tmp_path: Path) -> None:
    knowledge = make(tmp_path / "acme")
    data = knowledge.to_dict()
    rebuilt = KnowledgeBase.from_dict(data, path=tmp_path / "copy")
    assert rebuilt.records("Company") == knowledge.records("Company")
    assert rebuilt.project_id == knowledge.project_id

    name = next(key for key in data["files"] if key.startswith("ledger/transactions/"))
    data["files"][name] = data["files"][name].replace("Acme", "Acne")
    with pytest.raises(KnowledgeBaseError):
        KnowledgeBase.from_dict(data, path=tmp_path / "tampered")


def test_from_dict_rejects_paths_outside_the_knowledge_base(tmp_path: Path) -> None:
    data = make(tmp_path / "acme").to_dict()
    data["files"]["../escape.txt"] = "x"
    with pytest.raises(KnowledgeBaseError):
        KnowledgeBase.from_dict(data, path=tmp_path / "copy")
    assert not (tmp_path / "escape.txt").exists()


def test_git_package_versions_and_old_refs(tmp_path: Path) -> None:
    archive = tmp_path / "acme.ep"
    knowledge = make(tmp_path / "acme")
    knowledge.git.save(archive, "First pass", sync_coop=False)
    knowledge.record(
        "Acme",
        "employees",
        15,
        valid_from="2026-06-01",
        **{**EVIDENCE, "excerpt": "We are now 15 people."},
    )
    knowledge.git.save(archive, "Second source", sync_coop=False)

    assert [entry["message"] for entry in knowledge.git.log()] == ["Second source", "First pass"]
    latest = KnowledgeBase.git.load(archive, sync_coop=False)
    assert latest.records("Company")[0]["employees"] == [12, 15]
    first = KnowledgeBase.git.load(archive, ref="HEAD~1", sync_coop=False)
    assert first.records("Company")[0]["employees"] == 12
    assert not (latest.path / "manifest.json").exists()
    assert KnowledgeBase.git.open(archive).validate() == {"status": "ok", "errors": []}


def test_edsl_exports(tmp_path: Path) -> None:
    knowledge = make(tmp_path / "acme")
    scenarios = knowledge.to_scenario_list("Company")
    agents = knowledge.to_agent_list("Company")
    assert scenarios[0]["employees"] == 12
    assert agents[0].name == "Acme"
    assert agents[0].traits["employees"] == 12
    assert "entity_name" not in agents[0].traits


def test_from_epiq_copies_the_ledger_unchanged(tmp_path: Path) -> None:
    source = make(tmp_path / "acme")
    epiq = tmp_path / "epiq-project"
    shutil.copytree(source.path, epiq, ignore=shutil.ignore_patterns(".knowledge"))
    (epiq / "knowledge.toml").rename(epiq / "epiq.toml")

    with pytest.raises(KnowledgeBaseError) as wrong:
        KnowledgeBase.open(epiq)
    assert wrong.value.code == "epiq_project"

    copied = KnowledgeBase.from_epiq(epiq, tmp_path / "copied")
    assert copied.records("Company") == source.records("Company")
    assert (epiq / "epiq.toml").exists()


def test_example_is_deterministic_and_usable() -> None:
    first, second = KnowledgeBase.example(), KnowledgeBase.example()
    assert first.records("Company") == second.records("Company")
    first.entity("Company", "Beta")
    assert first.counts()["entities"] == 2


def test_temporary_knowledge_is_removed_with_the_object() -> None:
    knowledge = KnowledgeBase("Scratch")
    root = knowledge.path.parent
    assert root.exists()
    del knowledge
    import gc

    gc.collect()
    assert not root.exists()


def test_records_show_what_is_true_now_and_at_other_times(tmp_path: Path) -> None:
    knowledge = KnowledgeBase("People", path=tmp_path / "people")
    knowledge.kind("Person")
    knowledge.entity("Person", "Ada")
    knowledge.question("employer", "Person", "String")
    evidence = {**EVIDENCE, "excerpt": "Ada works at Acme."}
    acme = knowledge.record("Ada", "employer", "Acme", valid_from="2025-01-01", **evidence)
    knowledge.end_claim_validity(acme["claim_id"], "2026-03-01", "Left Acme")
    knowledge.record(
        "Ada", "employer", "Beta", valid_from="2026-03-01", **{**evidence, "excerpt": "Ada joined Beta."}
    )
    knowledge.record(
        "Ada", "employer", "Gamma", valid_from="2099-01-01", **{**evidence, "excerpt": "Ada will join Gamma."}
    )

    def employer(**kwargs):
        return knowledge.records("Person", **kwargs)[0]["employer"]

    assert employer() == "Beta"
    assert employer(valid_at="2025-06-01") == "Acme"
    assert employer(valid_at="2099-06-01") == ["Beta", "Gamma"]
    assert employer(valid_at=None) == ["Acme", "Beta", "Gamma"]
    assert knowledge.to_agent_list("Person")[0].traits["employer"] == "Beta"
    assert knowledge.to_scenario_list("Person", valid_at="2025-06-01")[0]["employer"] == "Acme"
