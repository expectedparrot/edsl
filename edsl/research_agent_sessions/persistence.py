"""Git package for a session snapshot, with a directly readable transcript."""

import json
import subprocess

from edsl.base import git_package as gitpkg
from edsl.base.git_accessor import GitBackedDescriptor, GitObjectSpec

_FORMAT = "edsl.research_agent_session.git_package"
_WARNED = set()


def _read(path, ref):
    from .session import ResearchAgentSession

    manifest = gitpkg.read_json_at_ref(
        path, "manifest.json", ref, error_cls=gitpkg.GitPackageError
    )
    if manifest.get("format") != _FORMAT or manifest.get("format_version") != 1:
        raise ValueError("Expected a version 1 ResearchAgentSession package")
    data = gitpkg.read_json_at_ref(
        path, "session.json", ref, error_cls=gitpkg.GitPackageError
    )
    commit = gitpkg.resolve_commit(path, ref)
    data["transcript"] = subprocess.check_output(
        ["git", "-C", str(path), "show", f"{commit}:chat_history.md"]
    ).decode("utf-8")
    return ResearchAgentSession.from_dict(data)


def _write(path, session):
    from edsl import __version__

    previous = gitpkg.read_manifest_file(path)
    if gitpkg.has_commits(path) and (
        previous.get("format") != _FORMAT
        or previous.get("session_id") != session.session_id
    ):
        raise ValueError("Choose a new package path for a different session or object")
    # Preserve snapshot bytes regardless of machine-specific Git attributes.
    (path / ".gitattributes").write_text(
        "* -text -ident -filter -working-tree-encoding -export-ignore -export-subst\n",
        encoding="ascii",
    )
    data = session.to_dict(False)
    transcript = data.pop("transcript")
    (path / "session.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (path / "chat_history.md").write_bytes(transcript.encode("utf-8"))
    manifest = dict(
        format=_FORMAT,
        format_version=1,
        edsl_version=__version__,
        object_type="ResearchAgentSession",
        edsl_class_name="ResearchAgentSession",
        session_id=session.session_id,
    )
    gitpkg.carry_package_metadata(previous, manifest)
    gitpkg.write_manifest_dict(path, manifest)
    # Required package files must be committed even when global ignores match.
    gitpkg.git(
        path, "add", "-f", "--",
        ".gitattributes", "manifest.json", "session.json", "chat_history.md",
    )
    return {}


class SessionPackage(gitpkg.GitPackage):
    def __init__(self, path):
        super().__init__(path, package_suffix=".ep", object_type="ResearchAgentSession")

    def html(self, filename=None, *, ref="HEAD"):
        return _read(self.path, ref).to_html(filename)


def _refresh(session, loaded):
    for key in (
        "session_id",
        "title",
        "description",
        "captured_at",
        "messages",
        "transcript",
        "files",
    ):
        setattr(session, key, getattr(loaded, key))


def session_git():
    return GitBackedDescriptor(
        lambda: GitObjectSpec(
            object_type="ResearchAgentSession",
            package_suffix=".ep",
            default_name="session",
            error_cls=gitpkg.GitPackageError,
            warning_cls=UserWarning,
            warned_paths=_WARNED,
            package_cls=SessionPackage,
            read=_read,
            write=_write,
            refresh=_refresh,
            accessor_key="_session_git_accessor",
            default_commit_message="Capture Research Agent session",
            writer_runs_git=True,  # _write stages its files with git add -f
        )
    )
