"""Read and download a user's Research Agent sessions."""

from __future__ import annotations

import os
import re
import shutil
import stat
import tempfile
import zipfile
from pathlib import Path, PurePosixPath, PureWindowsPath
from urllib.parse import quote

import click
import requests

from edsl.cli_shared import (
    EXIT_AUTH,
    EXIT_NOT_FOUND,
    EXIT_REMOTE,
    EXIT_USAGE,
    EXIT_VALIDATION,
    error,
    output,
    private_output,
)


_SESSION_ID = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)


def _coop_client():
    from edsl.coop import Coop

    client = Coop()
    if not client.has_api_key:
        error(
            "AUTH_ERROR",
            "Expected Parrot API key is not configured.",
            suggestion="Run 'ep auth login' or set EXPECTED_PARROT_API_KEY.",
            exit_code=EXIT_AUTH,
        )
    return client


def _get_json(client, endpoint: str, params: dict | None = None) -> dict:
    try:
        response = client.research_agent_get(endpoint, params=params)
    except requests.RequestException as exc:
        error(
            "REMOTE_ERROR",
            f"Could not reach the Research Agent service: {exc}",
            suggestion="Check your network connection and Expected Parrot URL.",
            exit_code=EXIT_REMOTE,
        )
    _check_response(response)
    try:
        data = response.json()
    except ValueError:
        error(
            "REMOTE_ERROR",
            "Research Agent returned an invalid JSON response.",
            suggestion="Retry later or contact Expected Parrot support.",
            exit_code=EXIT_REMOTE,
        )
    if not isinstance(data, dict):
        error(
            "REMOTE_ERROR",
            "Research Agent returned an unexpected response shape.",
            suggestion="Retry later or contact Expected Parrot support.",
            exit_code=EXIT_REMOTE,
        )
    return data


def _check_response(response: requests.Response) -> None:
    if response.status_code in (401, 403):
        error(
            "AUTH_ERROR",
            "The API key is invalid or does not have access to this Research Agent session.",
            suggestion="Check 'ep auth status' and confirm that the session belongs to your account.",
            exit_code=EXIT_AUTH,
        )
    if response.status_code == 404:
        error(
            "SESSION_NOT_FOUND",
            "Research Agent session or file was not found.",
            suggestion="Check the session id and file path.",
            exit_code=EXIT_NOT_FOUND,
        )
    if not response.ok:
        error(
            "REMOTE_ERROR",
            f"Research Agent request failed ({response.status_code}).",
            suggestion="Retry later or contact Expected Parrot support.",
            exit_code=EXIT_REMOTE,
        )


def _validate_session_id(session_id: str) -> None:
    if not _SESSION_ID.fullmatch(session_id):
        error(
            "USAGE_ERROR",
            f"Invalid Research Agent session UUID: {session_id}",
            suggestion="Pass a session UUID.",
            exit_code=EXIT_USAGE,
        )


def _extract_session_archive(archive_path: Path, output_dir: Path) -> int:
    """Safely extract a session ZIP into a new owner-only directory."""
    if os.path.lexists(output_dir):
        error(
            "USAGE_ERROR",
            f"Output directory already exists: {output_dir}",
            suggestion="Choose a new directory so existing files are never overwritten.",
            exit_code=EXIT_USAGE,
        )

    output_dir.parent.mkdir(parents=True, exist_ok=True)
    output_dir.mkdir(mode=0o700)
    root = output_dir.resolve()
    extracted_files = 0
    try:
        with zipfile.ZipFile(archive_path) as archive:
            for info in archive.infolist():
                name = info.filename
                posix_path = PurePosixPath(name)
                windows_path = PureWindowsPath(name)
                if (
                    not name
                    or chr(92) in name
                    or posix_path.is_absolute()
                    or windows_path.is_absolute()
                    or windows_path.drive
                    or ".." in posix_path.parts
                ):
                    raise ValueError("Archive contains an unsafe file path.")

                target = root.joinpath(*posix_path.parts)
                if not target.resolve().is_relative_to(root):
                    raise ValueError("Archive path escapes the output directory.")

                mode = info.external_attr >> 16
                if stat.S_ISLNK(mode):
                    raise ValueError("Archive contains a symbolic link.")
                if info.is_dir():
                    target.mkdir(mode=0o700, parents=True, exist_ok=True)
                    continue
                if stat.S_IFMT(mode) not in (0, stat.S_IFREG):
                    raise ValueError("Archive contains a non-regular file.")

                target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                file_descriptor = os.open(
                    target,
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                    0o600,
                )
                with os.fdopen(file_descriptor, "wb") as destination:
                    with archive.open(info) as source:
                        shutil.copyfileobj(source, destination, length=1024 * 64)
                extracted_files += 1
    except Exception:
        shutil.rmtree(output_dir, ignore_errors=True)
        raise
    return extracted_files


def _pull_files(client, session_id, output_dir):
    try:
        response = client.research_agent_get(
            f"sessions/{session_id}/download-zip",
            stream=True,
        )
    except requests.RequestException as exc:
        error(
            "REMOTE_ERROR",
            f"Could not reach the Research Agent service: {exc}",
            suggestion="Check your network connection and Expected Parrot URL.",
            exit_code=EXIT_REMOTE,
        )

    archive_bytes = 0
    with response:
        _check_response(response)
        with tempfile.TemporaryDirectory(prefix="ep-session-pull-") as temp_dir:
            archive_path = Path(temp_dir) / "session.zip"
            archive_descriptor = os.open(
                archive_path,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                0o600,
            )
            with os.fdopen(archive_descriptor, "wb") as archive_file:
                try:
                    for chunk in response.iter_content(chunk_size=1024 * 64):
                        if chunk:
                            archive_file.write(chunk)
                            archive_bytes += len(chunk)
                except requests.RequestException as exc:
                    error(
                        "REMOTE_ERROR",
                        f"Research Agent download interrupted: {exc}",
                        suggestion="Retry the pull.",
                        exit_code=EXIT_REMOTE,
                    )
            try:
                extracted_files = _extract_session_archive(
                    archive_path, output_dir.expanduser()
                )
            except (OSError, ValueError, zipfile.BadZipFile) as exc:
                error(
                    "REMOTE_ERROR",
                    f"Could not safely extract the Research Agent session: {exc}",
                    suggestion="Retry the pull or contact Expected Parrot support.",
                    exit_code=EXIT_REMOTE,
                )

    return archive_bytes, extracted_files


def register(research_agent: click.Group) -> None:
    @research_agent.command("sessions")
    @click.option(
        "--filter",
        "session_filter",
        type=click.Choice(["active", "all", "archived"]),
        default="all",
        show_default=True,
        help="Which sessions to list.",
    )
    @click.option("--page", type=click.IntRange(min=1), default=1, show_default=True)
    @click.option(
        "--page-size",
        type=click.IntRange(min=1, max=200),
        default=50,
        show_default=True,
        help="Maximum number of sessions to return.",
    )
    def sessions(session_filter: str, page: int, page_size: int) -> None:
        """List one page of your Research Agent sessions."""
        client = _coop_client()
        output(
            _get_json(
                client,
                "sessions",
                {
                    "filter": session_filter,
                    "page": page,
                    "page_size": page_size,
                },
            )
        )

    @research_agent.command("files")
    @click.argument("session_id")
    def files(session_id: str) -> None:
        """List files available in a Research Agent session."""
        _validate_session_id(session_id)
        client = _coop_client()
        output(_get_json(client, f"sessions/{session_id}/files"))

    @research_agent.command("session")
    @click.argument("session_id")
    @click.option(
        "--section",
        type=click.Choice(["metadata", "history", "shares", "files"]),
        default=None,
        help="Return one section instead of the combined session view.",
    )
    def session(session_id: str, section: str | None) -> None:
        """Show session metadata, conversation, shared links, and files."""
        _validate_session_id(session_id)
        client = _coop_client()
        if section:
            data = _get_json(client, f"sessions/{session_id}/{section}")
            if section == "shares":
                _add_share_urls(data, client)
            output(data)
            return

        data = {
            "session_id": session_id,
            "metadata": _get_json(client, f"sessions/{session_id}/metadata"),
            "history": _get_json(client, f"sessions/{session_id}/history"),
            "shares": _get_json(client, f"sessions/{session_id}/shares"),
            "files": _get_json(client, f"sessions/{session_id}/files"),
        }
        _add_share_urls(data["shares"], client)
        output(data)

    @research_agent.command("download")
    @click.argument("session_id")
    @click.option("--file", "file_path", default=None, help="Relative path of one session file.")
    @click.option("--zip", "zip_archive", is_flag=True, help="Download the complete session archive.")
    @click.option("--output", "output_path", required=True, type=click.Path(), help="Destination path.")
    def download(session_id: str, file_path: str | None, zip_archive: bool, output_path: str) -> None:
        """Download a session file or its complete archive."""
        _validate_session_id(session_id)
        if bool(file_path) == bool(zip_archive):
            error(
                "USAGE_ERROR",
                "Choose exactly one of --file or --zip.",
                suggestion="Use --file PATH or --zip.",
                exit_code=EXIT_USAGE,
            )
        if file_path is not None:
            if file_path.startswith("/") or ".." in file_path.split("/"):
                error(
                    "USAGE_ERROR",
                    "Session file path must stay inside the session.",
                    suggestion="Use a relative path from the session file listing.",
                    exit_code=EXIT_USAGE,
                )
            encoded_path = "/".join(quote(part, safe="") for part in file_path.split("/"))
            endpoint = f"sessions/{session_id}/files/{encoded_path}"
            kind = "file"
        else:
            endpoint = f"sessions/{session_id}/download-zip"
            kind = "zip"

        client = _coop_client()
        try:
            response = client.research_agent_get(endpoint, stream=True)
        except requests.RequestException as exc:
            error(
                "REMOTE_ERROR",
                f"Could not reach the Research Agent service: {exc}",
                suggestion="Check your network connection and Expected Parrot URL.",
                exit_code=EXIT_REMOTE,
            )
        with response:
            _check_response(response)
            with private_output(output_path) as temp_path:
                total_bytes = 0
                with temp_path.open("wb") as target:
                    try:
                        for chunk in response.iter_content(chunk_size=1024 * 64):
                            if chunk:
                                target.write(chunk)
                                total_bytes += len(chunk)
                    except requests.RequestException as exc:
                        error(
                            "REMOTE_ERROR",
                            f"Research Agent download interrupted: {exc}",
                            suggestion="Retry the download.",
                            exit_code=EXIT_REMOTE,
                        )
        output(
            {
                "session_id": session_id,
                "kind": kind,
                "file": file_path,
                "bytes": total_bytes,
                "output": str(Path(output_path)),
            }
        )

    @research_agent.command("pull")
    @click.argument("session_id")
    @click.option(
        "--output",
        "output_dir",
        required=True,
        type=click.Path(path_type=Path),
        help="New directory where the session files and chat history will be extracted.",
    )
    def pull(session_id: str, output_dir: Path) -> None:
        """Pull a complete session, including files and chat_history.md, locally."""
        _validate_session_id(session_id)
        client = _coop_client()
        archive_bytes, extracted_files = _pull_files(client, session_id, output_dir)

        output(
            {
                "session_id": session_id,
                "kind": "full_session",
                "files_extracted": extracted_files,
                "archive_bytes": archive_bytes,
                "output": str(output_dir.expanduser()),
            }
        )

    @research_agent.command("local")
    @click.option("--limit", type=click.IntRange(min=1), default=10, show_default=True)
    def local(limit):
        """List recent Claude Code sessions on this computer, newest first."""
        from edsl.research_agent_sessions.local import recent_transcripts

        output({"sessions": recent_transcripts(limit)})

    @research_agent.command("capture")
    @click.argument("session_id", metavar="SESSION")
    @click.option(
        "--output", "-o", "package", type=click.Path(path_type=Path), required=True
    )
    @click.option(
        "--description", default="", help="Description to index along with the title."
    )
    @click.option("--title", help="Title for a Claude Code session.")
    @click.option(
        "--mask-keys",
        is_flag=True,
        help="Replace text that looks like a key instead of stopping. "
        "Claude Code sessions only.",
    )
    @click.option(
        "--file",
        "extra_files",
        multiple=True,
        type=click.Path(exists=True, dir_okay=False),
        help="Also include this file. Repeat for more. Claude Code sessions only.",
    )
    @click.option(
        "--no-files",
        is_flag=True,
        help="Don't look for files the session worked on. Claude Code sessions only.",
    )
    def capture(
        session_id, package, description, title, mask_keys, extra_files, no_files
    ):
        """Capture a session into a Git-backed .ep object.

        SESSION is the ID of an Expected Parrot session, or the path of a Claude Code
        transcript (.jsonl) that `ep research-agent local` lists. Capturing a Claude Code
        session replaces your home folder, username and any email addresses, and stops if
        it finds text that looks like a key. It includes the files that the session named
        and that changed since it started, as they are.
        """
        from filelock import FileLock, Timeout

        is_local = session_id.endswith(".jsonl")
        if not is_local:
            _validate_session_id(session_id)
            if title or mask_keys or extra_files or no_files:
                error(
                    "USAGE_ERROR",
                    "--title, --mask-keys, --file and --no-files apply to Claude Code "
                    "transcripts.",
                    exit_code=EXIT_USAGE,
                )
        elif not Path(session_id).expanduser().is_file():
            error(
                "FILE_NOT_FOUND",
                f"No transcript at {session_id}.",
                suggestion="Run 'ep research-agent local' to list sessions.",
                exit_code=EXIT_NOT_FOUND,
            )
        if package.suffix != ".ep":
            error(
                "USAGE_ERROR",
                "Capture requires a .ep output path.",
                exit_code=EXIT_USAGE,
            )
        from edsl.research_agent_sessions.local import SecretsFound, capture_local

        client = None if is_local else _coop_client()
        replaced = skipped = None
        try:
            package.parent.mkdir(parents=True, exist_ok=True)
            with FileLock(str(package.with_name(f".{package.name}.lock")), timeout=0):
                if is_local:
                    snapshot, replaced, skipped = capture_local(
                        Path(session_id).expanduser(),
                        description,
                        title,
                        mask_keys,
                        find_files=not no_files,
                        extra_files=extra_files,
                    )
                else:
                    snapshot = _capture_snapshot(client, session_id, description)
                saved = snapshot.git.save(package, sync_coop=False)
        except Timeout:
            error(
                "PACKAGE_BUSY",
                "Another capture is writing this package.",
                exit_code=EXIT_USAGE,
            )
        except SecretsFound as exc:
            error(
                "SECRETS_FOUND",
                str(exc),
                suggestion="Nothing was saved. Add --mask-keys to replace them, and "
                "consider replacing the keys themselves.",
                exit_code=EXIT_VALIDATION,
            )
        except (KeyError, TypeError, ValueError, OSError, zipfile.BadZipFile) as exc:
            error("CAPTURE_ERROR", str(exc), exit_code=EXIT_VALIDATION)
        receipt = {
            "object_type": "ResearchAgentSession",
            "session_id": snapshot.session_id,
            "message_count": len(snapshot.messages),
            "file_count": len(snapshot.files),
            "saved": saved,
        }
        if is_local:
            receipt.update(
                title=snapshot.title,
                tool_call_count=len(snapshot.tool_calls),
                replaced=replaced,
                files=sorted(snapshot.files),
                files_left_out=skipped,
                next=f"Read it with 'ep open {package}', then upload it with "
                f"'ep push {package} --visibility private'.",
            )
        output(receipt)


def _capture_snapshot(client, session_id, description):
    from datetime import datetime, timezone

    from edsl import FileTree, ResearchAgentSession

    endpoint = f"sessions/{session_id}"
    before = _capture_history(client, endpoint)
    listing = _capture_listing(client, endpoint)
    with tempfile.TemporaryDirectory(prefix="ep-session-capture-") as tmp:
        root = Path(tmp) / "workspace"
        _pull_files(client, session_id, root)
        if before != _capture_history(client, endpoint) or listing != _capture_listing(
            client, endpoint
        ):
            error(
                "SESSION_CHANGED",
                "The session changed during capture.",
                suggestion="Retry when the session is idle.",
                exit_code=EXIT_REMOTE,
            )
        transcript_path = root / "chat_history.md"
        transcript = transcript_path.read_bytes().decode("utf-8")
        transcript_path.unlink()
        # The download service omits empty directories and zero-byte files.
        tree = FileTree.from_directory(root)
        files = dict(tree.items())
        directories = set(tree.directories)
        for entry in listing:
            name = entry["path"]
            if entry["is_dir"]:
                directories.add(name)
            elif name not in files:
                if entry["size"] != 0:
                    raise ValueError(f"Session archive is missing {name!r}")
                files[name] = ""
        return ResearchAgentSession(
            session_id=session_id,
            title=before[0],
            captured_at=datetime.now(timezone.utc).isoformat(),
            messages=before[1],
            transcript=transcript,
            files=FileTree(
                files, directories=directories, executables=tree.executables
            ),
            description=description,
        )


def _capture_listing(client, endpoint):
    return sorted(
        _get_json(client, f"{endpoint}/files")["files"], key=lambda item: item["path"]
    )


def _capture_history(client, endpoint):
    data = _get_json(client, f"{endpoint}/history")
    if data.get("turn_state") == "running":
        error(
            "SESSION_CHANGED",
            "The Research Agent session is running.",
            suggestion="Retry after the current turn finishes.",
            exit_code=EXIT_REMOTE,
        )
    messages = []
    for row in data["history"]:
        content = row["content"]
        if isinstance(content, list):
            content = "".join(
                block["text"]
                for block in content
                if isinstance(block, dict)
                and isinstance(block.get("text"), str)
                and block.get("type", "text") == "text"
            )
        messages.append(
            {
                "role": row["role"],
                "created_at": row.get("created_at"),
                "content": content or "",
            }
        )
    return data.get("title") or "Research Agent session", messages


def _add_share_urls(data: dict, client) -> None:
    from edsl.config import CONFIG

    public_base = str(CONFIG.EXPECTED_PARROT_URL).rstrip("/")
    for share in data.get("shares", []):
        token = share.get("share_token")
        if token:
            share["url"] = f"{public_base}/research-agent/share/{token}"
