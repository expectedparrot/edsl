"""Projects from the original Dossier preview keep their claims and history."""

import json

import pytest

from edsl import KnowledgeBase
from edsl.knowledge import KnowledgeBaseError, knowledge_base_git


def test_open_existing_directory_and_export_under_current_name(tmp_path):
    root = tmp_path / "research"
    original = KnowledgeBase.from_dict(KnowledgeBase.example().to_dict(), path=root)
    (root / "knowledge.toml").rename(root / "dossier.toml")
    (root / ".gitignore").write_text(".dossier/\n", encoding="utf-8")

    kb = KnowledgeBase.open(root)
    assert kb.project_id == original.project_id
    assert kb.records("Company")[0]["employees"] == 12
    assert kb.db.writer.lock_path.parent == root / ".dossier"
    assert kb.doctor()["healthy"]
    assert not (root / "knowledge.toml").exists()
    exported = kb.to_dict()
    assert exported["edsl_class_name"] == "KnowledgeBase"
    assert "knowledge.toml" in exported["files"]
    assert "dossier.toml" not in exported["files"]

    (root / "knowledge.toml").write_text("", encoding="utf-8")
    with pytest.raises(KnowledgeBaseError, match="Both"):
        KnowledgeBase.open(root)


def test_load_previous_serialized_object():
    old = KnowledgeBase.example().to_dict()
    old["edsl_class_name"] = "Dossier"
    old["files"]["dossier.toml"] = old["files"].pop("knowledge.toml")
    restored = KnowledgeBase.from_dict(old)
    assert restored.records("Company")[0]["employees"] == 12
    assert (restored.path / "knowledge.toml").is_file()


def test_save_new_version_of_previous_package(tmp_path, monkeypatch):
    archive = tmp_path / "research.ep"
    write = knowledge_base_git._write_knowledge

    def write_previous_format(path, obj, **kwargs):
        result = write(path, obj, **kwargs)
        (path / "knowledge.toml").rename(path / "dossier.toml")
        manifest = path / "manifest.json"
        data = json.loads(manifest.read_text(encoding="utf-8"))
        data.update(
            format="edsl.dossier.git_package",
            object_type="Dossier",
            edsl_class_name="Dossier",
        )
        manifest.write_text(json.dumps(data), encoding="utf-8")
        return result

    with monkeypatch.context() as patch:
        patch.setattr(knowledge_base_git, "_write_knowledge", write_previous_format)
        KnowledgeBase.example().git.save(archive, "First", sync_coop=False)

    assert KnowledgeBase.git.open(archive).validate()["status"] == "ok"
    kb = KnowledgeBase.git.load(archive, sync_coop=False)
    kb.kind("Market")
    kb.git.save(archive, "Second", sync_coop=False)
    previous = KnowledgeBase.git.load(archive, ref="HEAD~1", sync_coop=False)
    latest = KnowledgeBase.git.load(archive, sync_coop=False)
    assert previous.counts()["kinds"] == 1
    assert latest.counts()["kinds"] == 2
    assert previous.records("Company") == latest.records("Company")
    package = KnowledgeBase.git.open(archive)
    assert (package.path / "knowledge.toml").is_file()
    assert not (package.path / "dossier.toml").exists()
    manifest = json.loads((package.path / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["object_type"] == "KnowledgeBase"
    assert manifest["format"] == "edsl.knowledge.git_package"
