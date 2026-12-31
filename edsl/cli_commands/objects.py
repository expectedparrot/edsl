"""Object and Coop commands for the EDSL CLI."""

from __future__ import annotations

import contextlib
from datetime import datetime, timedelta, timezone
from pathlib import Path
import re
import sys
import shlex

import click

from edsl.base import git_catch_up
from edsl.base.coop_accessor import UNSET
from edsl.cli_shared import (
    cli_object_type,
    coop_content_identifier,
    EXIT_AUTH,
    EXIT_NOT_FOUND,
    EXIT_REMOTE,
    EXIT_USAGE,
    EXIT_VALIDATION,
    error,
    jsonable,
    LOCAL_ONLY_GIT_OBJECTS,
    load_git_object,
    load_openable_json,
    output,
)


TIME_FILTERS = {
    "created_since": ("created_ts", "since"),
    "created_before": ("created_ts", "before"),
    "updated_since": ("last_updated_ts", "since"),
    "updated_before": ("last_updated_ts", "before"),
}


def object_search_options(command):
    for name, (field, bound) in TIME_FILTERS.items():
        op = "on or after" if bound == "since" else "before"
        command = click.option("--" + name.replace("_", "-"), metavar="TIME",
                               help=f"Match {field} {op} TIME (ISO date/time in UTC or with offset, or age like 2d or 48h).")(command)
    command = click.option("--no-total", is_flag=True, help="Allow a date-filtered search to stop after finding the next page. Returns has_next.")(command)
    command = click.option("--starred-by-me", is_flag=True, help="Only objects you have starred.")(command)
    command = click.option("--min-stars", type=click.IntRange(0, 2147483647), help="Minimum number of stars, inclusive.")(command)
    command = click.option("--min-downloads", type=click.IntRange(0, 2147483647), help="Minimum number of downloads, inclusive.")(command)
    command = click.option("--sort-by", type=click.Choice(["created", "updated", "stars", "downloads", "relevance"]), default=None, help="Catalog text searches rank by relevance by default. Select a timestamp or count to override.")(command)
    command = click.option("--sort-ascending", is_flag=True, help="Sort oldest or lowest count first.")(command)
    command = click.option("--page_size", default=10, type=click.IntRange(1, 100), help="Results per page (max 100).")(command)
    command = click.option("--page", default=1, type=click.IntRange(min=1), help="Page number.")(command)
    command = click.option("--community", is_flag=True, default=False, help="Search other users' public objects.")(command)
    command = click.option("--visibility", default=None, help="Filter this scope by visibility (public, private, unlisted).")(command)
    command = click.option("--type", "obj_type", type=cli_object_type, metavar="TEXT", default=None, help="Filter by object type.")(command)
    command = click.option("--text", help='Match alias and description words, "phrases", OR alternatives, and -exclusions.')(command)
    command = click.option("--ownership", type=click.Choice(["mine", "shared"]), help="Narrow the personal library by ownership.")(command)
    command = click.option("--query", "-q", default=None, help="Search catalog aliases, descriptions, or UUIDs by substring.")(command)
    return command


def _utc_timestamp(text):
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    stamp = datetime.fromisoformat(text)
    return stamp.replace(tzinfo=timezone.utc) if stamp.tzinfo is None else stamp.astimezone(timezone.utc)


def _search_bounds(options):
    now = datetime.now(timezone.utc)
    bounds = {}
    for name, (field, bound) in TIME_FILTERS.items():
        value = options.get(name)
        if value is None:
            continue
        try:
            age = re.fullmatch(r"(\d+)([hd])", value)
            if age:
                unit = "hours" if age[2] == "h" else "days"
                stamp = now - timedelta(**{unit: int(age[1])})
            else:
                stamp = _utc_timestamp(value)
        except (ValueError, OverflowError):
            error("USAGE_ERROR", f"Invalid time for --{name.replace('_', '-')}: {value}",
                  suggestion="Use an ISO date, timestamp with UTC offset, or duration such as 48h or 2d.", exit_code=EXIT_USAGE)
        bounds.setdefault(field, {})[bound] = stamp
    for field, window in bounds.items():
        if "since" in window and "before" in window and window["since"] >= window["before"]:
            error("USAGE_ERROR", f"The start of the {field} window must precede its end.", exit_code=EXIT_USAGE)
    return bounds


def _matches_bounds(obj, bounds):
    for field, window in bounds.items():
        try:
            stamp = _utc_timestamp(obj[field])
        except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
            return False
        if "since" in window and stamp < window["since"]:
            return False
        if "before" in window and stamp >= window["before"]:
            return False
    return True


def _object_rows(coop, filters):
    source_page = 1
    while True:
        batch = coop.list(**filters, page=source_page, page_size=100)
        yield from batch
        last_page = getattr(batch, "total_pages", None)
        if not batch or (last_page is not None and source_page >= last_page):
            break
        if last_page is None and len(batch) < 100:
            break
        source_page += 1


def _filtered_page(candidates, bounds, page, page_size, *, no_total=False):
    from edsl.coop.coop_regular_objects import CoopRegularObjects

    offset = (page - 1) * page_size
    rows = []
    seen = set()
    for obj in candidates:
        if _matches_bounds(obj, bounds) and obj["uuid"] not in seen:
            if no_total and len(seen) == offset + page_size:
                return CoopRegularObjects(rows, current_page=page, page_size=page_size)
            if offset <= len(seen) < offset + page_size:
                rows.append(obj)
            seen.add(obj["uuid"])
    count = len(seen)
    return CoopRegularObjects(rows, current_page=page, page_size=page_size,
                              total_count=count, total_pages=(count + page_size - 1) // page_size)


def register(app: click.Group) -> None:
    @app.command("clone")
    @click.argument("identifier")
    @click.option("--path", "output_path", default=None, help="Package path to save to.")
    def clone_object(identifier, output_path):
        """Clone an EDSL object into a git-backed .ep package.

        IDENTIFIER is a git remote URL (.../obj-<uuid>.git), a uuid, an
        owner/alias, or a Coop URL. An object whose git repo you can read comes
        with its full history; any other is fetched from Coop. Cloning adds no
        commit of its own.
        """
        try:
            from edsl.base import git_package as gitpkg
            from edsl.config import CONFIG
            from edsl.coop import Coop

            url_uuid = gitpkg.uuid_from_remote_url(identifier)
            if url_uuid:
                if not _git_clone(identifier, output_path, source=identifier):
                    error(
                        "EMPTY_REPO",
                        f"{gitpkg.without_credentials(identifier)} has no commits yet.",
                        suggestion=f"Clone its uuid to fetch the object from Coop: ep clone {url_uuid}",
                        exit_code=EXIT_NOT_FOUND,
                    )
                return

            coop_identifier = coop_content_identifier(identifier, CONFIG.EXPECTED_PARROT_URL)
            coop_client = Coop()
            coop_info = None if _is_uuid(identifier) else _plain_dict(
                coop_client.get_metadata(coop_identifier)
            )
            object_uuid = identifier if coop_info is None else coop_info.get("uuid")
            remote_url = _own_repo_url(coop_client, object_uuid)
            alias = coop_info and coop_info.get("alias")
            if remote_url and _git_clone(remote_url, output_path, source=identifier, alias=alias):
                return

            obj = coop_client.get(coop_identifier)
            if coop_info is None:
                coop_info = _plain_dict(coop_client.get_metadata(coop_identifier))

            if not hasattr(obj, "git"):
                class_name = type(obj).__name__
                error(
                    "UNSUPPORTED_OBJECT",
                    f"Fetched object does not support git-backed packages: {class_name}",
                    suggestion=f"Use {class_name}.pull() from Python, or 'ep inspect' to view it.",
                    exit_code=EXIT_VALIDATION,
                )

            save_path = output_path or _default_clone_path(identifier, coop_info, obj)
            save_info = obj.git._save_overwriting_package(
                save_path, message=f"Clone {identifier}", coop_info=coop_info
            )

            data = {
                "object_type": type(obj).__name__,
                "path": str(obj.git.path),
                "source": identifier,
                "resolved_identifier": coop_identifier,
                "operation": "coop",
                "coop_info": coop_info,
                "save": save_info,
                "commit": save_info.get("commit"),
                "branch": save_info.get("branch"),
                "message": save_info.get("message"),
            }
            output(data)

        except SystemExit:
            raise
        except Exception as e:
            error(
                "CLONE_ERROR",
                str(e),
                suggestion="Check the identifier, your API key, and the destination path.",
                exit_code=EXIT_REMOTE,
            )


    def _git_clone(remote_url: str, output_path, *, source: str, alias=None) -> bool:
        """Clone ``remote_url`` into a package and output it; False, writing
        nothing, when the repo has no commits."""
        import os
        import shutil
        import tempfile
        import warnings

        from edsl.base import git_package as gitpkg

        object_uuid = gitpkg.uuid_from_remote_url(remote_url)
        save_path = output_path or _safe_clone_name(alias or f"obj-{object_uuid}")
        destination = gitpkg.clone_destination(save_path, package_suffix=".ep")
        exists = dict(
            code="USAGE_ERROR",
            message=f"Destination already exists: {destination}",
            suggestion="Pass --path to clone somewhere else.",
            exit_code=EXIT_USAGE,
        )
        if destination.exists():
            error(**exists)
        destination.parent.mkdir(parents=True, exist_ok=True)
        # Made in a folder of its own and put in place once, at the end: bringing
        # it up to date takes a while, and must not replace a file that is new there.
        with tempfile.TemporaryDirectory(dir=destination.parent, prefix=".") as scratch:
            made = Path(scratch) / destination.name
            worktree_path = gitpkg.clone_package(remote_url, made, package_suffix=".ep")
            if worktree_path is None:
                return False
            try:
                branch = gitpkg.current_branch(worktree_path)
                origin = gitpkg.remote_url(worktree_path, gitpkg.REMOTE_NAME)
                obj = load_git_object(made, sync_coop=False)
            finally:
                shutil.rmtree(worktree_path, ignore_errors=True)
            # A clone lacks the record of Coop's time: without this, opening it
            # would warn of a newer version. The clone is good if this fails.
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")  # it is in the output
                    warning = (git_catch_up.pull(obj.git) or {}).get("warning")
            except Exception as exc:
                warning = f"{made} was cloned, but not brought up to date: {exc}"
            if warning:
                warning = warning.replace(str(made), str(destination))
            commit = obj.git.commit
            try:
                os.link(made, destination)
            except FileExistsError:
                error(**exists)
            except OSError:  # no hard links on this disk
                if destination.exists():
                    error(**exists)
                made.replace(destination)
        output(
            {
                "object_type": type(obj).__name__,
                "path": str(destination),
                "source": source,
                "operation": "git",
                "remote_url": origin,
                "object_uuid": object_uuid,
                "coop_info": obj.git._read_coop_info(),
                "commit": commit,
                "branch": branch,
            },
            warnings=[warning] if warning else None,
        )
        return True


    def _is_uuid(value: str) -> bool:
        from uuid import UUID

        try:
            UUID(value)
        except (TypeError, ValueError):
            return False
        return True


    def _own_repo_url(coop_client, object_uuid):
        """The remote URL of your git repo for ``object_uuid``; None if you have
        none, or Coop has no git host."""
        if not object_uuid:
            return None
        try:
            response = coop_client._send_server_request(uri="api/v0/git-repos", method="GET")
            coop_client._resolve_server_response(response)
            repos = response.json().get("objects", [])
        except Exception:
            return None
        return next(
            (repo["remote_url"] for repo in repos if repo.get("uuid") == str(object_uuid)),
            None,
        )


    def _default_clone_path(identifier: str, coop_info: dict, obj) -> str:
        alias = coop_info.get("alias")
        if not alias and "/" in identifier and not identifier.startswith(("http://", "https://")):
            alias = identifier.strip("/").split("/")[-1]
        if not alias and coop_info.get("alias_url"):
            alias = str(coop_info["alias_url"]).rstrip("/").split("/")[-1]
        if not alias:
            alias = type(obj).__name__.lower()
        return _safe_clone_name(str(alias))


    def _safe_clone_name(value: str) -> str:
        safe = "".join(ch if ch.isalnum() or ch in ("-", "_", ".") else "-" for ch in value)
        safe = safe.strip(".-")
        return safe or "edsl_object"


    def _plain_dict(value) -> dict:
        if hasattr(value, "items"):
            return dict(value)
        if hasattr(value, "__dict__"):
            return {key: val for key, val in value.__dict__.items() if not key.startswith("_")}
        return {"value": str(value)}


    def _pushed_package(path: Path, *, missing_info_hint: str | None = None, sync_coop: bool = True):
        """The object in a local .ep package that has been pushed to Coop."""
        if not (path.is_dir() or path.suffix == ".ep"):
            error(
                "USAGE_ERROR",
                f"Expected a remote identifier or .ep package: {path}",
                suggestion="Use a UUID, URL, owner/alias, or a git-backed .ep package.",
                exit_code=EXIT_USAGE,
            )
        obj = load_git_object(path, sync_coop=sync_coop)
        if not obj.git._read_coop_info():
            error(
                "NO_COOP_INFO",
                f"No coop_info.json found for package: {path}",
                suggestion=missing_info_hint or "Use 'ep clone <owner>/<alias>' or 'ep push <path.ep>' first.",
                exit_code=EXIT_VALIDATION,
            )
        return obj


    def _remote_identifier(target: str, *, missing_info_hint: str | None = None) -> str:
        """Resolve a UUID/URL/owner-alias or a local .ep package to a remote identifier."""
        path = Path(target)
        if path.exists():
            obj = _pushed_package(path, missing_info_hint=missing_info_hint)
            return obj.git._coop_identifier(obj.git._read_coop_info())
        from edsl.config import CONFIG

        return coop_content_identifier(target, CONFIG.EXPECTED_PARROT_URL)


    def _coop_target(target: str):
        """``obj.coop`` for a pushed .ep package, else the coop accessor for a
        remote identifier."""
        from edsl.base.coop_accessor import BoundCoopAccessor

        path = Path(target)
        if path.exists():
            return _pushed_package(path, sync_coop=False).coop
        return BoundCoopAccessor(_remote_identifier(target))


    def _check_role(role, suggestion="Use viewer, commenter or editor (or view, comment, edit)."):
        from edsl.coop.coop_sharing import normalize_role
        from edsl.coop.exceptions import CoopValueError

        try:
            return normalize_role(role)
        except CoopValueError as exc:
            error("USAGE_ERROR", str(exc), suggestion=suggestion, exit_code=EXIT_USAGE)


    def _share_roles(shares) -> dict:
        """``--share user:role`` values as ``{user: role}``; a bare user is a viewer."""
        share_with = {}
        for value in shares:
            user, _, role = value.rpartition(":") if ":" in value else (value, "", "viewer")
            if not user:
                error("USAGE_ERROR", f"No user in --share {value}", suggestion="Use --share bob@example.com:edit.", exit_code=EXIT_USAGE)
            share_with[user] = _check_role(role, suggestion="Use --share user:viewer, user:commenter or user:editor.")
        return share_with


    def push_sharing_options(command):
        command = click.option("--org-role", default=None, help="Role everyone in your org gets: viewer, commenter, or editor.")(command)
        command = click.option("--share", "shares", multiple=True, metavar="USER[:ROLE]", help="Share with a username or email; ROLE is viewer (default), commenter, or editor. Repeatable.")(command)
        return command


    @app.command("push")
    @click.argument("object_path", type=click.Path(exists=True))
    @click.option("--alias", default=None, help="Short Expected Parrot alias.")
    @click.option("--description", default=None, help="Object description.")
    @click.option("--visibility", default=None, help="private, public, or unlisted.")
    @click.option("--force", is_flag=True, default=False, help="Patch an existing alias conflict when creating.")
    @push_sharing_options
    def push_object(object_path, alias, description, visibility, force, shares, org_role):
        """Push or patch an EDSL object on Expected Parrot.

        OBJECT_PATH is a git-backed .ep package, or a .json/.json.gz file for
objects that have no package format, such as prompts. Other regular files
        are published as FileStore objects. A package goes to Coop, which picks
        its uuid on the first push; the package records it, then its history goes
        to the obj-<uuid> git repo Coop hands out, unless Coop has no git host.

        \b
        Examples:
          ep push survey.ep
          ep push prompt.json --alias my-prompt
          ep push report.html --alias my-report --visibility unlisted
          ep push survey.ep --share bob@example.com:edit --org-role view
        """
        source_path = Path(object_path)
        sharing = {"share_with": _share_roles(shares), "org_role": _check_role(org_role)}
        try:
            if source_path.is_file() and source_path.name.endswith((".json", ".json.gz")):
                _push_json_object(source_path, alias, description, visibility, force, sharing)
                return

            if source_path.is_file() and source_path.suffix != ".ep":
                _push_raw_file(source_path, alias, description, visibility, force, sharing)
                return

            if not (source_path.is_dir() or source_path.suffix == ".ep"):
                error(
                    "USAGE_ERROR",
                    f"Push requires an existing file or a git-backed .ep package: {object_path}",
                    suggestion="Pass a regular file to publish it as a FileStore, or pass an EDSL .ep package.",
                    exit_code=EXIT_USAGE,
                )

            if source_path.is_dir() and not (source_path / "manifest.json").is_file():
                error(
                    "USAGE_ERROR",
                    f"Directory is not an EDSL .ep package: {object_path}",
                    suggestion="Pass a regular file to publish it as a FileStore, or pass a directory containing an EDSL package manifest.",
                    exit_code=EXIT_USAGE,
                )

            obj = load_git_object(source_path, sync_coop=False)
            if hasattr(obj, "git") and git_catch_up.covered_uuid(obj.git) is None:
                obj.git._coop_pull_if_remote_updated(
                    message=f"Coop sync {obj.git._spec.object_type}"
                )
            if type(obj).__name__ in LOCAL_ONLY_GIT_OBJECTS:
                error(
                    "UNSUPPORTED_OBJECT",
                    f"{type(obj).__name__} packages can't be pushed to Expected Parrot yet.",
                    suggestion="Keep the package local: save, tag, diff, and load versions with its .git methods.",
                    exit_code=EXIT_USAGE,
                )
            if not hasattr(obj, "git"):
                error(
                    "UNSUPPORTED_OBJECT",
                    f"Object does not support git-backed packages: {type(obj).__name__}",
                    suggestion="Use an EDSL object type with .git support.",
                    exit_code=EXIT_VALIDATION,
                )

            from edsl.base.git_accessor import GitPushError

            had_coop_info = _object_has_coop_info(obj)
            try:
                info = obj.coop.push(
                    description=description,
                    alias=alias,
                    visibility=visibility,
                    force=force,
                    message=f"Push {source_path.name} to Expected Parrot",
                    **sharing,
                )
            except GitPushError as exc:
                error(
                    "GIT_PUSH_ERROR",
                    str(exc),
                    suggestion="Coop has the object. Run 'ep push' again to retry the git push.",
                    exit_code=EXIT_REMOTE,
                    details=[jsonable(exc.result)],
                )
            except git_catch_up.CoopStepError as exc:
                error(
                    "COOP_PUSH_ERROR",
                    str(exc),
                    suggestion="Run the same command again. If Coop refused an option, change it.",
                    exit_code=EXIT_REMOTE,
                    details=[jsonable(exc.result)],
                )
            except git_catch_up.CatchUpError as exc:
                error("PUSH_STOPPED", str(exc), exit_code=EXIT_REMOTE)

            output(
                {
                    "object_type": type(obj).__name__,
                    "source": str(source_path),
                    "path": str(obj.git.path) if getattr(obj.git, "path", None) else None,
                    "operation": "patch" if had_coop_info else "push",
                    "coop_info": info.get("coop_info"),
                    "remote_url": (
                        info["git"].get("remote_url")
                        or obj.git.remotes().get(info["git"]["remote"])
                        if "git" in info
                        else None
                    ),
                    "commit": info.get("commit"),
                    "branch": info.get("branch"),
                    "message": info.get("message"),
                    "result": info,
                }
            )

        except SystemExit:
            raise
        except Exception as e:
            error(
                "PUSH_ERROR",
                str(e),
                suggestion="Check the object path, alias, visibility, and Expected Parrot API key.",
                exit_code=EXIT_REMOTE,
            )


    def _push_raw_file(source_path: Path, alias, description, visibility, force, sharing):
        """Wrap a regular file in FileStore and publish it as a new object."""
        import base64

        from edsl.coop.suggested_alias import suggested_alias
        from edsl.scenarios import FileStore

        try:
            source_bytes = source_path.read_bytes()
            try:
                source_bytes.decode("utf-8")
                binary = False
            except UnicodeDecodeError:
                binary = True
            file_store = FileStore(
                str(source_path),
                binary=binary,
                base64_string=base64.b64encode(source_bytes).decode("ascii"),
            )
        except Exception:
            error(
                "FILE_READ_ERROR",
                f"Could not read file for publishing: {source_path.name}",
                suggestion="Check that the file is readable and is a supported FileStore input.",
                exit_code=EXIT_VALIDATION,
            )

        if alias is None:
            alias = suggested_alias(source_path.stem)
        # Coop's FileStore upload helper prints progress directly to stdout.
        # Keep the CLI's stdout reserved for its JSON response.
        with contextlib.redirect_stdout(sys.stderr):
            info = file_store.coop.push(
                description=description, alias=alias, visibility=visibility, force=force, **sharing
            )
        output(
            {
                "object_type": "FileStore",
                "source": str(source_path),
                "operation": "push",
                "coop_info": jsonable(info),
            }
        )


    def _push_json_object(source_path: Path, alias, description, visibility, force, sharing):
        """Push a JSON-serialized object as a new Expected Parrot object.

        Only for objects with no .ep package format. Package-backed objects must
        be pushed as packages, which record the Coop object they belong to.
        """
        from edsl.coop.suggested_alias import suggested_alias

        obj = load_openable_json(source_path)
        if hasattr(obj, "git"):
            error(
                "USAGE_ERROR",
                f"{type(obj).__name__} must be pushed as a git-backed .ep package: {source_path}",
                suggestion="Save the object as a .ep package first, then run 'ep push <path.ep>'.",
                exit_code=EXIT_USAGE,
            )
        if alias is None:
            alias = suggested_alias(source_path.name.split(".json")[0])
        info = obj.coop.push(
            description=description, alias=alias, visibility=visibility, force=force, **sharing
        )
        output(
            {
                "object_type": type(obj).__name__,
                "source": str(source_path),
                "operation": "push",
                "coop_info": jsonable(info),
            }
        )


    @app.command("log")
    @click.argument("object_path", type=click.Path(exists=True))
    @click.option("-n", "--max-count", type=int, default=None, help="Show at most this many commits.")
    @click.option("--oneline", is_flag=True, default=False, help="One '<short commit> <message>' line per commit.")
    def log_object(object_path, max_count, oneline):
        """Show the commit history in a git-backed .ep package, newest first.

        Compare two survey saves with ep surveys diff. To recover a draft by its
        question wording or choices, use ep surveys find-revisions.
        Use ep inspect FILE --ref COMMIT --save COPY.ep to export one revision.
        """
        import shutil

        from edsl.base import git_package as gitpkg
        from edsl.surveys.survey_git import FORMAT_NAME as survey_format

        source_path = Path(object_path)
        try:
            unpacked = not source_path.is_dir()
            worktree_path = (
                gitpkg.unpack_package_archive(source_path, package_suffix=".ep")
                if unpacked
                else source_path
            )
            try:
                commits = gitpkg.GitPackage(
                    worktree_path, package_suffix=".ep", object_type="object"
                ).log()
                is_survey_history = len(commits) > 1 and gitpkg.read_manifest_file(worktree_path).get("format") == survey_format
            finally:
                if unpacked:
                    shutil.rmtree(worktree_path, ignore_errors=True)
            commits = commits[:max_count] if max_count is not None else commits
            if oneline:
                commits = [f"{entry['commit'][:7]} {entry['message']}" for entry in commits]
            data = {"path": str(source_path), "commits": commits}
            if is_survey_history:
                data["find_by_question"] = shlex.join(["ep", "surveys", "find-revisions", str(source_path), "--help"])
                data["compare_latest"] = shlex.join(["ep", "surveys", "diff", str(source_path)])
            if source_path.is_file():
                data["revision_help"] = (
                    f"Use ep inspect {shlex.quote(str(source_path))} --ref COMMIT --markdown to read "
                    "a listed revision, or replace --markdown with --save COPY.ep to export it."
                )
            output(data)
        except SystemExit:
            raise
        except Exception as e:
            error(
                "LOG_ERROR",
                str(e),
                suggestion="Pass a git-backed .ep package.",
                exit_code=EXIT_VALIDATION,
            )


    @app.command("pull")
    @click.argument("object_path", type=click.Path(exists=True))
    def pull_object(object_path):
        """Update a git-backed package from its git repo, then from Coop.

        Fast-forwards from origin if the package has one, then fetches the
        Coop object if Coop has a newer version than the package records. A
        survey with a git repo gets Coop's newer version through that repo.
        """
        source_path = Path(object_path)
        try:
            from edsl.base import git_package as gitpkg

            if not (source_path.is_dir() or source_path.suffix == ".ep"):
                error(
                    "USAGE_ERROR",
                    f"Pull requires a git-backed .ep package: {object_path}",
                    suggestion="Use 'ep clone <owner>/<alias>' first, or pass a .ep package path.",
                    exit_code=EXIT_USAGE,
                )

            obj = load_git_object(source_path, sync_coop=False)
            has_origin = gitpkg.REMOTE_NAME in obj.git.remotes()
            if not has_origin and not _object_has_coop_info(obj):
                error(
                    "NO_REMOTE",
                    f"Package has no git remote and no coop_info.json: {object_path}",
                    suggestion="Use 'ep clone <owner>/<alias>' or 'ep push <path.ep>' first.",
                    exit_code=EXIT_VALIDATION,
                )

            before = obj.git.commit
            binding = obj.git._read_coop_info() if _object_has_coop_info(obj) else None
            git_info = info = None
            if type(obj).__name__ == "FileTree" and binding:
                info = obj.git.coop_pull()
                changed = obj.git.commit != before
            elif pulled := git_catch_up.pull(obj.git):
                git_info = info = pulled
                binding = obj.git._read_coop_info()
                changed = obj.git.commit != before
            else:
                git_info = obj.git.pull(remote=gitpkg.REMOTE_NAME) if has_origin else None
                if _object_has_coop_info(obj):
                    info = obj.git._coop_pull_if_remote_updated(
                        message=f"Pull {source_path.name} from Expected Parrot"
                    )
                    binding = obj.git._read_coop_info()
                changed = obj.git.commit != before
            output(
                {
                    "object_type": type(obj).__name__,
                    "source": str(source_path),
                    "path": str(obj.git.path) if getattr(obj.git, "path", None) else str(source_path),
                    "operation": "updated" if changed else "unchanged",
                    "coop_info": binding,
                    "commit": obj.git.commit,
                    "branch": obj.git.current_branch,
                    "git": git_info,
                    "result": info,
                },
                warnings=[info["warning"]] if info and "warning" in info else None,
            )

        except SystemExit:
            raise
        except git_catch_up.CatchUpError as e:
            error("PULL_ERROR", str(e), exit_code=EXIT_REMOTE)
        except Exception as e:
            error(
                "PULL_ERROR",
                str(e),
                suggestion="Check the package path, its remotes, and your Expected Parrot API key.",
                exit_code=EXIT_REMOTE,
            )


    def _object_has_coop_info(obj) -> bool:
        try:
            return obj.git._read_coop_info() is not None
        except Exception:
            return False


    @app.command("metadata")
    @click.argument("target")
    def metadata(target):
        """Get remote metadata by identifier or linked .ep package. Use ep inspect for local contents."""
        try:
            from edsl.coop import Coop

            identifier = _remote_identifier(
                target,
                missing_info_hint=f"Inspect the local package with {shlex.join(['ep', 'inspect', '--', target])}.",
            )
            output(jsonable(Coop().get_metadata(identifier)))
        except SystemExit:
            raise
        except Exception as e:
            error(
                "METADATA_ERROR",
                str(e),
                suggestion="Check the object identifier and your Expected Parrot API key.",
                exit_code=EXIT_REMOTE,
            )


    @app.command("update-metadata")
    @click.argument("target")
    @click.option("--description", default=None, help="New object description.")
    @click.option("--alias", default=None, help="New object alias.")
    @click.option("--visibility", default=None, help="private, public, or unlisted.")
    def update_metadata(target, description, alias, visibility):
        """Update remote object metadata without changing object contents."""
        if description is None and alias is None and visibility is None:
            error(
                "USAGE_ERROR",
                "Nothing to update.",
                suggestion="Provide at least one of --description, --alias, or --visibility.",
                exit_code=EXIT_USAGE,
            )
        try:
            from edsl.coop import Coop

            identifier = _remote_identifier(target)
            result = Coop().patch_metadata(
                identifier,
                description=description,
                alias=alias,
                visibility=visibility,
            )
            output(jsonable(result))
        except SystemExit:
            raise
        except Exception as e:
            error(
                "METADATA_ERROR",
                str(e),
                suggestion="Check the object identifier, metadata values, and API key.",
                exit_code=EXIT_REMOTE,
            )


    def _sharing_command(code: str, suggestion: str, run) -> None:
        try:
            output(jsonable(run()))
        except SystemExit:
            raise
        except Exception as e:
            error(code, str(e), suggestion=suggestion, exit_code=EXIT_REMOTE)


    def _require_people_or_org(users, org) -> None:
        if users or org:
            return
        error(
            "USAGE_ERROR",
            "Name who to change: --user, --org, or both.",
            suggestion="Pass --user USERNAME_OR_EMAIL (repeatable) or --org.",
            exit_code=EXIT_USAGE,
        )


    @app.command("share")
    @click.argument("target")
    @click.option("--user", "users", multiple=True, help="Expected Parrot username or email. Repeatable.")
    @click.option("--org", is_flag=True, default=False, help="Share with everyone in your org.")
    @click.option("--role", default="viewer", show_default=True, help="viewer, commenter, or editor (or view, comment, edit).")
    @click.option("--no-notify", is_flag=True, default=False, help="Don't email the people given access.")
    def share(target, users, org, role, no_notify):
        """Give people or your org a role on a remote object or pushed .ep package.

        A person's own role overrides what the org gives them. Only the owner
        changes access.

        \b
        Examples:
          ep share survey.ep --user bob@example.com --role edit
          ep share alice/survey --org --role view
        """
        _require_people_or_org(users, org)
        role = _check_role(role)
        _sharing_command(
            "SHARE_ERROR",
            "Check the object identifier, recipient, role, and API key.",
            lambda: _coop_target(target).update_permissions(
                users={user: role for user in users},
                org_role=role if org else UNSET,
                notify=not no_notify,
                notify_org=not no_notify,
            ),
        )


    @app.command("unshare")
    @click.argument("target")
    @click.option("--user", "users", multiple=True, help="Expected Parrot username or email. Repeatable.")
    @click.option("--org", is_flag=True, default=False, help="Remove your org's access.")
    def unshare(target, users, org):
        """Remove people's direct access, or your org's, to a remote object or pushed .ep package."""
        _require_people_or_org(users, org)
        _sharing_command(
            "SHARE_ERROR",
            "Check the object identifier, recipient, and API key.",
            lambda: _coop_target(target).update_permissions(
                users={user: None for user in users},
                org_role=None if org else UNSET,
            ),
        )


    @app.command("shared")
    @click.argument("target")
    def shared(target):
        """Show who can access a remote object or pushed .ep package: the owner,
        your org's role, and each person's role."""
        _sharing_command(
            "SHARE_ERROR",
            "Check the object identifier and API key.",
            lambda: _coop_target(target).permissions(),
        )


    @app.command("transfer")
    @click.argument("target")
    @click.option("--to", "new_owner", required=True, help="New owner's email or username; they need an account.")
    @click.option("--drop-alias", is_flag=True, default=False, help="Clear the alias if the new owner already uses it.")
    def transfer(target, new_owner, drop_alias):
        """Make another Expected Parrot user the owner of a remote object or
        pushed .ep package. You keep editor access. Someone outside your org
        is offered it and becomes the owner once they accept ("status":
        "pending" until then)."""
        _sharing_command(
            "TRANSFER_ERROR",
            "Check the object identifier and the new owner's email; pass --drop-alias if they already use the alias.",
            lambda: _coop_target(target).transfer_owner(new_owner, drop_alias=drop_alias),
        )


    @app.command("delete")
    @click.argument("target")
    @click.option("--yes", is_flag=True, default=False, help="Confirm deletion.")
    def delete(target, yes):
        """Delete a remote object, and its git repo with it.

        TARGET is a uuid, URL, owner/alias, or a pushed .ep package.
        """
        if not yes:
            error(
                "CONFIRMATION_REQUIRED",
                "Deleting a remote object requires --yes.",
                suggestion="Re-run with --yes if you intend to permanently delete this object.",
                exit_code=EXIT_USAGE,
            )
        try:
            from edsl.coop import Coop

            identifier = _remote_identifier(target)
            output(jsonable(Coop().delete(identifier)))
        except SystemExit:
            raise
        except Exception as e:
            error(
                "DELETE_ERROR",
                str(e),
                suggestion="Check the object identifier and API key.",
                exit_code=EXIT_REMOTE,
            )


    # ---------------------------------------------------------------------------
    # ep search
    # ---------------------------------------------------------------------------

    def _search_objects(query, obj_type, visibility, community, page, page_size, sort_by, sort_ascending, bounds, no_total, text, ownership, activity):
        from requests.exceptions import ConnectionError, Timeout
        from edsl.coop.exceptions import CoopServerResponseError, CoopSearchFiltersUnsupported

        try:
            from edsl.coop import Coop
            coop_client = Coop(interactive=False)

            kwargs = {"community": community, **activity}
            if sort_by is not None:
                kwargs["sort_by"] = sort_by
            if sort_ascending:
                kwargs["sort_ascending"] = True
            if query:
                kwargs["search_query"] = query
            if obj_type:
                kwargs["object_type"] = obj_type
            if visibility:
                kwargs["visibility"] = visibility

            if text is not None:
                kwargs["search_text"] = text
            if ownership:
                kwargs["ownership"] = ownership
            date_params = {
                name: bounds[field][bound].isoformat() for name, (field, bound) in TIME_FILTERS.items()
                if bound in bounds.get(field, {})
            }
            if obj_type == "research_agent_session":
                kwargs["include_chats"] = True
            warnings = []
            try:
                result = coop_client.list(**kwargs, **date_params, page=page, page_size=page_size)
            except CoopSearchFiltersUnsupported:
                if text or ownership or activity or sort_by not in (None, "created") or not bounds:
                    raise
                # Legacy Coop servers ignore date parameters. Filter their complete
                # metadata stream before paginating, as previous CLI versions did.
                result = _filtered_page(_object_rows(coop_client, kwargs), bounds, page, page_size, no_total=no_total)

            objects = []
            for item in result:
                obj = {}
                if hasattr(item, 'items'):
                    obj = dict(item)
                elif hasattr(item, '__dict__'):
                    obj = {k: v for k, v in item.__dict__.items() if not k.startswith('_')}
                else:
                    obj = dict(item) if hasattr(item, '__iter__') else {"value": str(item)}
                objects.append(obj)

            data = {
                "objects": objects,
                "page": page,
                "page_size": page_size,
                "returned_count": len(objects),
                "query": query,
                "type": obj_type,
                "visibility": visibility,
                "community": community,
                **activity,
            }
            for attr in ("current_page", "total_pages", "total_count"):
                if hasattr(result, attr):
                    data[attr] = getattr(result, attr)
            if hasattr(result, "has_next"):
                data["has_next"] = result.has_next
            elif no_total:
                pages = data.get("total_pages")
                data["has_next"] = page < pages if pages is not None else len(objects) == page_size
            if hasattr(result, "page_size"):
                data["page_size"] = getattr(result, "page_size")
            if bounds:
                data["time_filters"] = date_params
            if text:
                data["search_text"] = text
            if ownership:
                data["ownership"] = ownership
            if sort_by is not None:
                data["sort_by"] = sort_by
            if sort_ascending:
                data["sort_ascending"] = True
            if not objects and page == 1 and not community and obj_type != "research_agent_session" and visibility in (None, "public"):
                warnings.append(
                    "Searched objects you own or that were shared with you. "
                    "Add --community to search the public library."
                )
            output(data, warnings=warnings)

        except SystemExit:
            raise
        except (ConnectionError, Timeout) as e:
            error("SEARCH_ERROR", str(e),
                  suggestion="Check network access to the Expected Parrot API, then retry the search.",
                  exit_code=EXIT_REMOTE)
        except CoopSearchFiltersUnsupported as exc:
            if activity or sort_by in ("stars", "downloads"):
                error("UNSUPPORTED_SEARCH_FILTERS", str(exc).splitlines()[0],
                      suggestion="Use a Coop server with star and download search support.",
                      exit_code=EXIT_REMOTE)
            error("UNSUPPORTED_SEARCH_FILTERS", "This Coop server does not support structured object search.",
                  suggestion="Use a Coop server with structured search enabled, or use --query for substring search.",
                  exit_code=EXIT_REMOTE)
        except CoopServerResponseError as e:
            if e.status_code in (401, 403):
                error("AUTH_ERROR", "Coop denied access to this search.",
                      suggestion="Check 'ep auth status' and account permissions.", exit_code=EXIT_AUTH)
            if e.status_code == 422:
                error("VALIDATION_ERROR", f"Coop rejected the search parameters. {e.server_message}",
                      suggestion="Check the requested filters with 'ep search --help'.", exit_code=EXIT_VALIDATION)
            error("SEARCH_ERROR", str(e).splitlines()[0],
                  suggestion="Check the Expected Parrot service response and try again.", exit_code=EXIT_REMOTE)
        except Exception as e:
            error("SEARCH_ERROR", str(e),
                   suggestion="Check your API key with 'ep auth status'.",
                   exit_code=EXIT_REMOTE)

    @app.command("search")
    @click.argument("terms", nargs=-1)
    @object_search_options
    def search(terms, query, obj_type, visibility, community, page, page_size, sort_by, sort_ascending, no_total, text, ownership, starred_by_me, min_stars, min_downloads, **time_filters):
        """Search descriptions of objects you own or that were shared with you.

        For the public library, use ep objects search "research topic" --community.
        """
        if terms:
            if query is not None:
                error("USAGE_ERROR", "Search text supplied twice.",
                      suggestion="Use positional search terms or --query.", exit_code=EXIT_USAGE)
            query = " ".join(terms)
        if text is not None and (query is not None or not text.strip() or len(text) > 200):
            error("USAGE_ERROR", "Supply --text alone with 1–200 characters, or use --query.", exit_code=EXIT_USAGE)
        if ownership and community:
            error("USAGE_ERROR", "--ownership cannot be combined with --community.", exit_code=EXIT_USAGE)
        activity = {key: value for key, value in (
            ("min_stars", min_stars), ("min_downloads", min_downloads),
        ) if value is not None}
        if starred_by_me:
            activity["starred_by_me"] = True
        if sort_by == "relevance" and not (text or query):
            error("USAGE_ERROR", "Relevance sorting requires a search with --query or --text.", exit_code=EXIT_USAGE)
        _search_objects(query, obj_type, visibility, community, page, page_size, sort_by, sort_ascending,
                        _search_bounds(time_filters), no_total, text, ownership, activity)
