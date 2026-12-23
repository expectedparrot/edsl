import shutil
from pathlib import Path

import pytest

from edsl import Dossier
from edsl.dossier import DossierError

EVIDENCE = {
    "source_title": "Acme profile",
    "source_type": "web",
    "url": "https://example.com/acme",
    "retrieved_at": "2026-01-02",
    "excerpt": "Acme has 12 employees.",
}


def make(path: Path | None = None) -> Dossier:
    dossier = Dossier("Acme research", path=path)
    dossier.kind("Company")
    dossier.entity("Company", "Acme")
    dossier.question("employees", "Company", "Int", label="Employees")
    dossier.record("Acme", "employees", 12, valid_from="2026-01-01", **EVIDENCE)
    return dossier


def test_names_resolve_and_records_show_current_values(tmp_path: Path) -> None:
    dossier = make(tmp_path / "acme")

    assert dossier.counts() == {
        "kinds": 1,
        "entities": 1,
        "questions": 1,
        "evidence": 1,
        "claims": 1,
    }
    assert dossier.records("Company") == [
        {"entity_id": dossier.entity_id("Acme"), "entity_name": "Acme", "employees": 12}
    ]
    assert str(dossier) == "Dossier('Acme research', 1 entities, 1 claims)"


def test_reopening_a_directory_finds_the_same_dossier(tmp_path: Path) -> None:
    make(tmp_path / "acme")
    reopened = Dossier.open(tmp_path / "acme")
    assert reopened.records("Company")[0]["employees"] == 12


def test_missing_dossier_and_unknown_names_are_clear_errors(tmp_path: Path) -> None:
    with pytest.raises(DossierError) as missing:
        Dossier.open(tmp_path / "nowhere")
    assert missing.value.code == "dossier_not_found"

    dossier = make(tmp_path / "acme")
    with pytest.raises(DossierError) as unknown:
        dossier.record("Nobody", "employees", 1, valid_from="2026-01-01", **EVIDENCE)
    assert unknown.value.code == "entity_not_found"

    dossier.entity("Company", "Acme")
    with pytest.raises(DossierError) as ambiguous:
        dossier.entity_id("Acme")
    assert ambiguous.value.code == "ambiguous_entity"


def test_superseding_keeps_history(tmp_path: Path) -> None:
    dossier = make(tmp_path / "acme")
    claim = dossier.claims()[0]["claim_id"]
    evidence = dossier.capture_evidence(
        source_title="Hiring post",
        source_type="web",
        url="https://example.com/jobs",
        retrieved_at="2026-06-02",
        excerpt="We are now 15 people.",
    )["evidence_id"]
    dossier.supersede_claim(
        claim, 15, valid_from="2026-06-01", evidence_ids=[evidence], reason="Hired three"
    )

    assert dossier.records("Company")[0]["employees"] == 15
    assert len(dossier.claims(include_closed=True)) == 2


def test_to_dict_round_trip_checks_digests(tmp_path: Path) -> None:
    dossier = make(tmp_path / "acme")
    data = dossier.to_dict()
    rebuilt = Dossier.from_dict(data, path=tmp_path / "copy")
    assert rebuilt.records("Company") == dossier.records("Company")
    assert rebuilt.project_id == dossier.project_id

    name = next(key for key in data["files"] if key.startswith("ledger/transactions/"))
    data["files"][name] = data["files"][name].replace("Acme", "Acne")
    with pytest.raises(DossierError):
        Dossier.from_dict(data, path=tmp_path / "tampered")


def test_from_dict_rejects_paths_outside_the_dossier(tmp_path: Path) -> None:
    data = make(tmp_path / "acme").to_dict()
    data["files"]["../escape.txt"] = "x"
    with pytest.raises(DossierError):
        Dossier.from_dict(data, path=tmp_path / "copy")
    assert not (tmp_path / "escape.txt").exists()


def test_git_package_versions_and_old_refs(tmp_path: Path) -> None:
    archive = tmp_path / "acme.ep"
    dossier = make(tmp_path / "acme")
    dossier.git.save(archive, "First pass", sync_coop=False)
    dossier.record(
        "Acme",
        "employees",
        15,
        valid_from="2026-06-01",
        **{**EVIDENCE, "excerpt": "We are now 15 people."},
    )
    dossier.git.save(archive, "Second source", sync_coop=False)

    assert [entry["message"] for entry in dossier.git.log()] == ["Second source", "First pass"]
    latest = Dossier.git.load(archive, sync_coop=False)
    assert latest.records("Company")[0]["employees"] == [12, 15]
    first = Dossier.git.load(archive, ref="HEAD~1", sync_coop=False)
    assert first.records("Company")[0]["employees"] == 12
    assert not (latest.path / "manifest.json").exists()
    assert Dossier.git.open(archive).validate() == {"status": "ok", "errors": []}


def test_edsl_exports(tmp_path: Path) -> None:
    dossier = make(tmp_path / "acme")
    scenarios = dossier.to_scenario_list("Company")
    agents = dossier.to_agent_list("Company")
    assert scenarios[0]["employees"] == 12
    assert agents[0].name == "Acme"
    assert agents[0].traits["employees"] == 12
    assert "entity_name" not in agents[0].traits


def test_from_epiq_copies_the_ledger_unchanged(tmp_path: Path) -> None:
    source = make(tmp_path / "acme")
    epiq = tmp_path / "epiq-project"
    shutil.copytree(source.path, epiq, ignore=shutil.ignore_patterns(".dossier"))
    (epiq / "dossier.toml").rename(epiq / "epiq.toml")

    with pytest.raises(DossierError) as wrong:
        Dossier.open(epiq)
    assert wrong.value.code == "epiq_project"

    copied = Dossier.from_epiq(epiq, tmp_path / "copied")
    assert copied.records("Company") == source.records("Company")
    assert (epiq / "epiq.toml").exists()


def test_example_is_deterministic_and_usable() -> None:
    first, second = Dossier.example(), Dossier.example()
    assert first.records("Company") == second.records("Company")
    first.entity("Company", "Beta")
    assert first.counts()["entities"] == 2


def test_temporary_dossier_is_removed_with_the_object() -> None:
    dossier = Dossier("Scratch")
    root = dossier.path.parent
    assert root.exists()
    del dossier
    import gc

    gc.collect()
    assert not root.exists()


def test_records_show_what_is_true_now_and_at_other_times(tmp_path: Path) -> None:
    dossier = Dossier("People", path=tmp_path / "people")
    dossier.kind("Person")
    dossier.entity("Person", "Ada")
    dossier.question("employer", "Person", "String")
    evidence = {**EVIDENCE, "excerpt": "Ada works at Acme."}
    acme = dossier.record("Ada", "employer", "Acme", valid_from="2025-01-01", **evidence)
    dossier.end_claim_validity(acme["claim_id"], "2026-03-01", "Left Acme")
    dossier.record(
        "Ada", "employer", "Beta", valid_from="2026-03-01", **{**evidence, "excerpt": "Ada joined Beta."}
    )
    dossier.record(
        "Ada", "employer", "Gamma", valid_from="2099-01-01", **{**evidence, "excerpt": "Ada will join Gamma."}
    )

    def employer(**kwargs):
        return dossier.records("Person", **kwargs)[0]["employer"]

    assert employer() == "Beta"
    assert employer(valid_at="2025-06-01") == "Acme"
    assert employer(valid_at="2099-06-01") == ["Beta", "Gamma"]
    assert employer(valid_at=None) == ["Acme", "Beta", "Gamma"]
    assert dossier.to_agent_list("Person")[0].traits["employer"] == "Beta"
    assert dossier.to_scenario_list("Person", valid_at="2025-06-01")[0]["employer"] == "Acme"
