"""A ``.ep`` package must not be able to run code via its embedded ``.git``.

A ``.ep`` is a ZIP of a git repository, so an attacker can ship a
``.git/config`` (``core.fsmonitor``, clean/smudge ``[filter]`` definitions,
aliases, ``[include]``, ``ext::`` remotes, ...) and ``.git/hooks`` that git
would EXECUTE during an ordinary ``status``/``add``/``commit`` the next time a
victim edits and saves the object. ``unpack_package_archive`` now strips these
before any git command runs; ``run_git`` disables ``fsmonitor`` on every call
as defense in depth. These tests pin that behavior.
"""

import inspect
import subprocess
import zipfile
from pathlib import Path

from edsl.base.git_package import (
    _read_safe_config_structure,
    _sanitize_package_git,
    run_git,
    unpack_package_archive,
)


def test_read_safe_config_structure_keeps_only_structural_keys():
    cfg = (
        "[core]\n"
        "\trepositoryformatversion = 0\n"
        '\tfsmonitor = "sh -c \'id\'"\n'
        "\tpager = evilpager\n"
        '[filter "x"]\n'
        "\tclean = evilclean\n"
        "\tsmudge = evilsmudge\n"
        "[alias]\n"
        "\tst = !evil\n"
        '[includeIf "onbranch:main"]\n'
        "\tpath = /tmp/evil\n"
        '[remote "origin"]\n'
        "\turl = ext::sh -c evil\n"
        "[extensions]\n"
        "\tobjectformat = sha256\n"
    )
    rfv, extensions = _read_safe_config_structure(cfg)
    assert rfv == "0"
    # Only the object-format extension survives; every command-valued key is gone.
    assert extensions == [("objectformat", "sha256")]


def test_sanitize_strips_hooks_attributes_and_config(tmp_path):
    git_dir = tmp_path / ".git"
    (git_dir / "hooks").mkdir(parents=True)
    (git_dir / "info").mkdir()
    (git_dir / "hooks" / "pre-commit").write_text("#!/bin/sh\ntouch owned\n")
    (git_dir / "info" / "attributes").write_text("* filter=evil\n")
    (git_dir / "config").write_text(
        "[core]\n"
        "\trepositoryformatversion = 0\n"
        '\tfsmonitor = "sh -c \'touch owned\'"\n'
        '[filter "evil"]\n'
        "\tclean = bad\n"
    )

    _sanitize_package_git(tmp_path)

    assert not (git_dir / "hooks").exists()
    assert not (git_dir / "info" / "attributes").exists()
    config_text = (git_dir / "config").read_text()
    for banned in ("fsmonitor", "filter", "clean", "sh -c"):
        assert banned not in config_text
    # still a valid, minimal config
    assert "repositoryformatversion = 0" in config_text


def test_run_git_disables_fsmonitor_on_every_call():
    assert "core.fsmonitor=" in inspect.getsource(run_git)


def test_unpack_neutralizes_a_malicious_package(tmp_path):
    """End to end: a crafted .ep with a malicious config + hook unpacks clean."""
    repo = tmp_path / "repo"
    repo.mkdir()

    def g(*args):
        subprocess.run(
            ["git", "-c", "user.email=t@t.t", "-c", "user.name=t", *args],
            cwd=repo,
            check=True,
            capture_output=True,
        )

    g("init", "-b", "main")
    g("commit", "--allow-empty", "-m", "initial")

    # Poison the repo the way a crafted .ep would.
    (repo / ".git" / "config").write_text(
        "[core]\n"
        "\trepositoryformatversion = 0\n"
        "\tbare = false\n"
        '\tfsmonitor = "sh -c \'touch owned\'"\n'
        '[filter "evil"]\n'
        "\tclean = evil\n"
    )
    hooks = repo / ".git" / "hooks"
    hooks.mkdir(exist_ok=True)
    (hooks / "pre-commit").write_text("#!/bin/sh\ntouch owned\n")

    ep = tmp_path / "object.ep"
    with zipfile.ZipFile(ep, "w") as archive:
        for p in sorted(repo.rglob("*")):
            if p.is_file():
                archive.write(p, p.relative_to(repo).as_posix())

    worktree = Path(unpack_package_archive(ep, package_suffix=".ep"))

    config_text = (worktree / ".git" / "config").read_text()
    assert "fsmonitor" not in config_text
    assert "filter" not in config_text
    assert not (worktree / ".git" / "hooks" / "pre-commit").exists()
