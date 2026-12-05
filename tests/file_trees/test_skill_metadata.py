import json

import pytest
from click.testing import CliRunner

from edsl import FileTree
from edsl.__main__ import app


def test_skill_metadata_reads_only_root_front_matter():
    content = """---
name: example
description: >-
  Browse a collection
  of skills.
tags: [research, discovery]
extra:
  attempts: 2
  note: |
    ---
    Keep this delimiter in the note.
---
# Instructions
---
name: body
"""
    tree = FileTree(
        {
            "SKILL.md": ("\ufeff" + content.replace("\n", "\r\n")).encode(),
            "references/SKILL.md": "another document",
        }
    )
    assert tree.skill_metadata() == {
        "name": "example",
        "description": "Browse a collection of skills.",
        "tags": ["research", "discovery"],
        "extra": {"attempts": 2, "note": "---\nKeep this delimiter in the note.\n"},
    }


@pytest.mark.parametrize(
    ("files", "detail"),
    [
        ({"nested/SKILL.md": ""}, "root"),
        ({"SKILL.md": b"\xff"}, "UTF-8"),
        ({"SKILL.md": "# No header"}, "front matter"),
        ({"SKILL.md": "---\nname: unfinished"}, "enclosed"),
        ({"SKILL.md": "---\n[broken\n---"}, "YAML"),
        ({"SKILL.md": "---\n- a list\n---"}, "mapping"),
        ({"SKILL.md": "---\ndescription: Use this\n---"}, "name"),
        ({"SKILL.md": "---\nname: example\ndescription: '  '\n---"}, "description"),
        ({"SKILL.md": "---\nname: 123\ndescription: Use this\n---"}, "string"),
    ],
)
def test_invalid_skill_metadata(files, detail):
    with pytest.raises(ValueError) as exc:
        FileTree(files).skill_metadata()
    assert "SKILL.md" in str(exc.value)
    assert detail in str(exc.value)


def test_inspect_skill_by_revision(tmp_path):
    package = tmp_path / "skill.ep"
    name = "example"
    description = "Use for **drafts**."
    first = FileTree(
        {
            "SKILL.md": f"---\nname: {name}\ndescription: {description}\ntags: [a]\n---\nPrivate body"
        }
    ).save(package)
    FileTree({"SKILL.md": "# Working draft"}).save(package)
    runner = CliRunner()

    def inspect(*args):
        result = runner.invoke(app, ["inspect", str(package), *args])
        assert result.exit_code == 0, result.output
        return result.output

    original = json.loads(inspect("--ref", first["commit"], "--sample", "0"))
    assert original["data"]["skill"] == {"name": name, "description": description}
    assert not original["warnings"]
    preview = inspect("--ref", first["commit"], "--markdown")
    assert "**example**" in preview and "drafts" in preview
    assert "Private body" not in preview

    current = json.loads(inspect())
    assert "skill" not in current["data"]
    assert current["data"]["paths"] == ["SKILL.md"]
    assert current["warnings"][0]["code"] == "INVALID_SKILL_METADATA"
    assert "SKILL.md" in current["warnings"][0]["message"]

    FileTree({"notes/SKILL.md": "an unrelated nested file"}).save(package)
    plain = json.loads(inspect())
    assert "skill" not in plain["data"] and not plain["warnings"]
