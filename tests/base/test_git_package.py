import shutil
from zipfile import ZipFile

from edsl.base import git_package as gitpkg
from edsl.base.git_package import _exclude_from_package_archive


def test_package_archive_excludes_transient_git_pack_files():
    assert _exclude_from_package_archive(".git/objects/pack/tmp_pack_abc123")
    assert _exclude_from_package_archive(".git/objects/pack/tmp_idx_abc123")
    assert not _exclude_from_package_archive(".git/objects/pack/pack-abc123.pack")
    assert not _exclude_from_package_archive(".git/objects/pack/pack-abc123.idx")


def test_large_package_completes_repack_before_archiving(tmp_path):
    repo = tmp_path / "survey"
    gitpkg.init_package(repo)
    gitpkg.git(repo, "config", "gc.auto", "1")
    gitpkg.git(repo, "config", "gc.autoDetach", "true")
    gitpkg.git(repo, "config", "maintenance.autoDetach", "true")
    for index in range(1024):
        (repo / str(index)).write_text(f"question {index}\n")

    from unittest.mock import patch

    with patch.object(gitpkg.subprocess, "run", wraps=gitpkg.subprocess.run) as run:
        gitpkg.commit_paths(repo, ".", message="Import question bank")
    commit = next(call.args[0] for call in run.call_args_list if "commit" in call.args[0])
    assert "maintenance.autoDetach=false" in commit
    assert "gc.autoDetach=false" in commit
    # Git versions differ in when they schedule automatic maintenance.
    # Force a packed database for the archive round trip on every runner.
    gitpkg.git(repo, "repack", "-ad")
    assert list((repo / ".git/objects/pack").glob("*.pack"))
    archive = gitpkg.pack_package_archive(
        repo, tmp_path / "survey.ep", package_suffix=".ep"
    )
    reopened = tmp_path / "reopened"
    with ZipFile(archive) as package:
        package.extractall(reopened)
    gitpkg.git(reopened, "fsck", "--full")
    assert (
        len(
            gitpkg.git(
                reopened, "ls-tree", "--name-only", "HEAD", capture=True
            ).splitlines()
        )
        == 1024
    )

    # Older writers zipped only regular files, so all the revision data
    # survived repacking but the required empty refs directory did not.
    legacy = tmp_path / "legacy.ep"
    with ZipFile(archive) as source, ZipFile(legacy, "w") as target:
        for entry in source.infolist():
            if not entry.is_dir():
                target.writestr(entry, source.read(entry))
    restored = gitpkg.unpack_package_archive(legacy, package_suffix=".ep")
    try:
        gitpkg.git(restored, "fsck", "--full")
    finally:
        shutil.rmtree(restored)
