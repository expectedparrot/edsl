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
        "\tworktreeconfig = true\n"  # must NOT survive: re-enables config.worktree
        "\tbogus = anything\n"
    )
    s = _read_safe_config_structure(cfg)
    assert s["rfv"] == "0"
    # Only the allow-listed object-format extension survives; worktreeconfig and
    # every command-valued key are gone.
    assert s["extensions"] == [("objectformat", "sha256")]
    # The ext:: command-transport remote URL is NOT preserved.
    assert s["remotes"].get("origin", {}).get("url") is None


def test_read_safe_config_structure_rejects_bad_extension_values():
    # An allow-listed key with a value outside its fixed set is dropped.
    s = _read_safe_config_structure(
        "[extensions]\n\tobjectformat = ../../evil\n\trefstorage = files\n"
    )
    assert s["rfv"] == "0"
    assert s["extensions"] == [("refstorage", "files")]


def test_safe_remote_is_preserved_so_pull_still_works():
    # A clone stores origin in the package config; a legitimate URL must survive
    # the rewrite (or `pull` can no longer fast-forward), while ext:: cannot.
    from edsl.base.git_package import _build_safe_config

    cfg = (
        "[core]\n\trepositoryformatversion = 0\n"
        '[remote "origin"]\n'
        "\turl = file:///srv/repos/obj.git\n"
        "\tfetch = +refs/heads/*:refs/remotes/origin/*\n"
        '\tuploadpack = evil-pack-command\n'  # command key: must be dropped
        '[branch "main"]\n'
        "\tremote = origin\n"
        "\tmerge = refs/heads/main\n"
    )
    s = _read_safe_config_structure(cfg)
    assert s["remotes"]["origin"]["url"] == "file:///srv/repos/obj.git"
    assert s["remotes"]["origin"]["fetch"] == ["+refs/heads/*:refs/remotes/origin/*"]
    assert s["branches"]["main"] == {"remote": "origin", "merge": "refs/heads/main"}
    rendered = _build_safe_config(s)
    assert "file:///srv/repos/obj.git" in rendered
    assert 'fetch = +refs/heads/*:refs/remotes/origin/*' in rendered
    assert "uploadpack" not in rendered  # command-valued remote key dropped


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


def test_run_git_hardens_every_call():
    src = inspect.getsource(run_git)
    for flag in (
        "core.fsmonitor=",
        "core.hooksPath=/dev/null",
        "protocol.ext.allow=never",
        "submodule.recurse=false",
        "diff.ignoreSubmodules=all",
    ):
        assert flag in src


def test_run_git_does_not_execute_fsmonitor(tmp_path):
    """Behavior check: run_git must not run a config-set fsmonitor command."""
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    marker = tmp_path / "owned"
    (repo / ".git" / "config").write_text(
        "[core]\n\trepositoryformatversion = 0\n\tbare = false\n"
        f"\tfsmonitor = \"sh -c 'touch {marker}'\"\n"
    )
    (repo / "f.txt").write_text("x")

    # sanity: plain git honors the fsmonitor command (the payload is live here)
    subprocess.run(["git", "add", "-A"], cwd=repo, capture_output=True)
    if not marker.exists():
        import pytest

        pytest.skip("git did not invoke fsmonitor in this environment")
    marker.unlink()

    # run_git, which injects -c core.fsmonitor=, must NOT run it
    run_git(["git", "-C", str(repo), "add", "-A"])
    assert not marker.exists()


def test_quoted_and_commented_structural_values_are_kept(tmp_path):
    # git accepts objectformat = "sha256" and trailing comments; the sanitizer
    # must read them the way git does, or it would drop a real object format.
    s = _read_safe_config_structure(
        "[core]\n"
        '\trepositoryformatversion = "1"\n'
        "[extensions]\n"
        '\tobjectformat = "sha256"  # quoted + comment\n'
    )
    assert s["rfv"] == "1"
    assert s["extensions"] == [("objectformat", "sha256")]


def test_argument_injection_remote_urls_are_rejected():
    from edsl.base.git_package import _is_safe_remote_url

    assert _is_safe_remote_url("https://example.com/r.git")
    assert _is_safe_remote_url("file:///srv/r.git")
    assert not _is_safe_remote_url("ext::sh -c evil")
    assert not _is_safe_remote_url("-oProxyCommand=evil")
    assert not _is_safe_remote_url("ssh://-evil/x")
    assert not _is_safe_remote_url("git@-evil:x")


def test_sanitize_removes_submodule_gitdirs_and_nested_git(tmp_path):
    git_dir = tmp_path / ".git"
    (git_dir / "modules" / "sub").mkdir(parents=True)
    (git_dir / "modules" / "sub" / "config").write_text('\tfsmonitor = "sh -c owned"\n')
    (git_dir / "config").write_text("[core]\n\trepositoryformatversion = 0\n")
    nested = tmp_path / "vendor" / ".git"
    nested.mkdir(parents=True)
    (nested / "config").write_text('\tfsmonitor = "sh -c owned"\n')

    _sanitize_package_git(tmp_path)

    assert not (git_dir / "modules").exists()
    assert not nested.exists()


def test_sanitize_removes_git_dir_redirections(tmp_path):
    git_dir = tmp_path / ".git"
    (git_dir / "objects" / "info").mkdir(parents=True)
    (git_dir / "worktrees" / "wt").mkdir(parents=True)
    (git_dir / "config").write_text("[core]\n\trepositoryformatversion = 0\n")
    # redirections that would make git read config/hooks/objects from elsewhere
    (git_dir / "commondir").write_text("../evil-common\n")
    (git_dir / "config.worktree").write_text('\tfsmonitor = "sh -c owned"\n')
    (git_dir / "objects" / "info" / "alternates").write_text("/evil/objects\n")

    _sanitize_package_git(tmp_path)

    assert not (git_dir / "commondir").exists()
    assert not (git_dir / "config.worktree").exists()
    assert not (git_dir / "objects" / "info" / "alternates").exists()
    assert not (git_dir / "worktrees").exists()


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
