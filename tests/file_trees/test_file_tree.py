import base64
import hashlib
import json
import re
import shutil
import subprocess
import zipfile

import pytest
from click.testing import CliRunner
from markdown_it import MarkdownIt

from edsl import FileStore, FileTree
from edsl.__main__ import app


def cli(*args):
    result = CliRunner().invoke(app, [str(arg) for arg in args])
    assert result.exit_code == 0, result.output
    envelope = json.loads(result.output)
    assert envelope["status"] == "ok"
    assert not envelope["warnings"]
    return envelope["data"]


def test_restore_blog_revisions_from_portable_package(tmp_path):
    source = tmp_path / "post"
    images = source / "images"
    images.mkdir(parents=True)
    # Two one-pixel PNGs.
    red = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4z8AAAAMBAQDJ/pLvAAAAAElFTkSuQmCC"
    )
    blue = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGNgYPgPAAEDAQAIicLsAAAAAElFTkSuQmCC"
    )
    (images / "a.png").write_bytes(red)
    (images / "b.png").write_bytes(red)
    first_md = b"# Draft\r\n\r\n![A](images/a.png)\r\n![B](images/b.png)\r\n"
    (source / "report.md").write_bytes(first_md)
    package = tmp_path / "post.ep"
    create = ("file-trees", "create", source, "-o", package)
    first = cli(*create)["saved"]["commit"]
    assert cli(*create)["saved"]["status"] == "unchanged"
    with zipfile.ZipFile(package) as archive:
        assert archive.read("text/report.md") == first_md
        prefix = ".git/edsl-filetree/assets/"
        assert [p for p in archive.namelist() if p.startswith(prefix)] == [
            prefix + hashlib.sha256(red).hexdigest()
        ]

    (images / "a.png").write_bytes(blue)
    (images / "b.png").unlink()
    second_md = b"# Final\n\n![A](images/a.png)\n"
    (source / "report.md").write_bytes(second_md)
    second = cli(*create)["saved"]["commit"]
    assert cli("validate", "--file", package)["valid"]
    assert cli("inspect", package, "--ref", first)["file_count"] == 3
    assert [row["commit"] for row in cli("log", package)["commits"]] == [second, first]

    loaded = FileTree.load(package)
    assert "+# Final" in loaded.git.diff(first, second)
    work = loaded.git.worktree_path
    for image in (red, blue):
        blob = (
            subprocess.check_output(["git", "hash-object", "--stdin"], input=image)
            .strip()
            .decode()
        )
        assert (
            subprocess.run(["git", "-C", str(work), "cat-file", "-e", blob]).returncode
            != 0
        )
    clone = tmp_path / "copy.ep"
    shutil.copyfile(package, clone)
    shutil.rmtree(source)
    package.unlink()
    for commit, markdown, contents in (
        (first, first_md, {"images/a.png": red, "images/b.png": red}),
        (second, second_md, {"images/a.png": blue}),
    ):
        dest = tmp_path / commit
        cli("file-trees", "materialize", clone, "--ref", commit, "-o", dest)
        assert (dest / "report.md").read_bytes() == markdown
        html = MarkdownIt().render((dest / "report.md").read_text())
        sources = re.findall(r'<img src="([^"]+)"', html)
        assert {name: (dest / name).read_bytes() for name in sources} == contents
        assert set(FileTree.from_directory(dest)) == {"report.md", *contents}


def test_skill_tree_round_trip(tmp_path):
    root = tmp_path / "skill"
    (root / "assets" / "empty").mkdir(parents=True)
    (root / "scripts").mkdir()
    (root / ".git").mkdir()
    (root / ".git" / "description").write_text("repository metadata")
    (root / ".gitattributes").write_text("*.md export-ignore\n")
    (root / ".gitignore").write_text("*.md\n")
    (root / "SKILL.md").write_text("## Skill\n")
    (root / "job.json").write_bytes(b"{}")
    script = root / "scripts" / "run"
    script.write_text("#!/bin/sh\n")
    script.chmod(0o755)
    tree = FileTree.from_directory(root, blob_paths=["job.json"])
    assert tree["job.json"] == b"{}"
    package = tmp_path / "skill.ep"
    tree.save(package)
    tree = FileTree.load(package)
    json_file = tmp_path / "skill.json"
    tree.save(json_file)
    assert FileTree.load(json_file) == tree
    dest = tmp_path / "dest"
    dest.mkdir()
    tree.materialize(dest)
    assert (dest / "scripts" / "run").stat().st_mode & 0o111
    assert (dest / "assets" / "empty").is_dir()
    assert not (dest / ".git").exists()
    assert FileTree.from_directory(dest, blob_paths=["job.json"]) == tree
    with pytest.raises(FileExistsError):
        tree.materialize(dest)


def test_capture_individual_sources(tmp_path):
    path = tmp_path / "notes.txt"
    path.write_text("old")
    store = FileStore(str(path))
    path.write_text("new")
    tree = FileTree({"skill/intro": path, "skill/end": store})
    path.unlink()
    assert dict(tree) == {"skill/intro": "new", "skill/end": "old"}


@pytest.mark.parametrize(
    "name",
    ["", "/abs", "../escape", "a/../b", "a//b", "a/./b", "C:/a", r"a\b", ".git/config"],
)
def test_invalid_path(name):
    with pytest.raises(ValueError):
        FileTree({name: b"data"})


def test_collisions_and_links(tmp_path):
    with pytest.raises(ValueError):
        FileTree({"file": "", "file/child": b""})
    with pytest.raises(ValueError):
        FileTree({"A/file": b"", "a/other": ""})
    (tmp_path / "link").symlink_to(tmp_path.parent, target_is_directory=True)
    with pytest.raises(ValueError, match="symbolic link"):
        FileTree.from_directory(tmp_path)
    with pytest.raises(FileExistsError):
        FileTree.example().materialize(tmp_path / "link")


def test_validation_rejects_bad_content_and_preserves_other_package(tmp_path):
    from edsl import Collection

    package = tmp_path / "other.ep"
    Collection("example").save(package)
    original = package.read_bytes()
    with pytest.raises(ValueError, match="FileTree package"):
        FileTree.example().save(package)
    assert package.read_bytes() == original
    result = CliRunner().invoke(
        app,
        [
            "validate",
            "--type",
            "file_tree",
            "--json",
            '{"files":{"x":{"base64":"!!!"}}}',
        ],
    )
    assert result.exit_code == 5
    assert json.loads(result.output)["status"] == "error"


def test_concurrent_captures_and_save_from_old_instance(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    package = tmp_path / "tree.ep"
    first = FileTree({"report.md": "first"})
    first.save(package)
    start = Barrier(2)

    def capture(text):
        start.wait()
        return FileTree({"report.md": text}).save(package)["commit"]

    with ThreadPoolExecutor(max_workers=2) as pool:
        commits = list(pool.map(capture, ["red", "blue"]))
    assert [FileTree.git.load(package, ref=c)["report.md"] for c in commits] == [
        "red",
        "blue",
    ]
    first.save(package)
    assert len(first.git.log()) == 4
    assert FileTree.load(package)["report.md"] == "first"


def test_repeated_saves_release_previous_worktrees(tmp_path):
    package = tmp_path / "tree.ep"
    tree = FileTree({"report.md": "first", "image.bin": b"\x00image"})
    first = tree.save(package)["commit"]
    for _ in range(3):
        previous = tree.git.worktree_path
        assert tree.save(package)["status"] == "unchanged"
        assert not previous.exists()
        assert tree.git.worktree_path.is_dir()
        assert tree.git.log()[0]["commit"] == first

    # A separately loaded instance owns an independent copy and remains usable.
    loaded = FileTree.load(package)
    previous = loaded.git.worktree_path
    FileTree({"report.md": "second"}).save(package)
    loaded.save(package)
    assert not previous.exists()
    assert len(loaded.git.log()) == 3
    assert FileTree.load(package)["image.bin"] == b"\x00image"
    assert tree.git.log()[0]["commit"] == first


def test_failed_save_discards_new_worktree_and_restores_previous_binding(
    tmp_path, monkeypatch
):
    from dataclasses import replace
    from edsl.file_trees import persistence

    package = tmp_path / "tree.ep"
    tree = FileTree.example()
    tree.save(package)
    previous = tree.git.worktree_path
    previous_commit = tree.git.commit
    original = package.read_bytes()
    allocated = []
    new_worktree = persistence.gitpkg.new_package_worktree

    def tracked_worktree(path):
        worktree = new_worktree(path)
        allocated.append(worktree)
        return worktree

    def failed_write(path, instance):
        (path / "partial-write.txt").write_text("incomplete")
        raise OSError("simulated write failure")

    monkeypatch.setattr(persistence.gitpkg, "new_package_worktree", tracked_worktree)
    monkeypatch.setattr(tree.git, "_spec", replace(tree.git._spec, write=failed_write))
    with pytest.raises(OSError, match="simulated write failure"):
        tree.save(package)

    assert allocated and all(not path.exists() for path in allocated)
    assert tree.git.worktree_path == previous
    assert previous.is_dir()
    assert tree.git.commit == previous_commit
    assert tree.git.log()[0]["commit"] == previous_commit
    assert package.read_bytes() == original
