"""Move FileTree assets with parent-object authorization and verified content addresses."""

import base64
import hashlib
import json
import re
import tempfile
from pathlib import Path
from uuid import UUID

from edsl.base import git_package as git
from edsl.scenarios import FileStore
from .persistence import asset_directory, _check_format


def checksums(path):
    sha, md5 = hashlib.sha256(), hashlib.md5(usedforsecurity=False)
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            sha.update(chunk)
            md5.update(chunk)
    return sha.hexdigest(), base64.b64encode(md5.digest()).decode("ascii")


def check_checkout(work, commit):
    # A portable package copies working files. Only regular package files may
    # enter a checkout that we will subsequently archive for another user.
    listing = git.git(work, "ls-tree", "-rz", commit, capture=True)
    for entry in listing.split("\0"):
        if not entry:
            continue
        metadata, path = entry.split("\t", 1)
        if metadata.split()[0] not in {"100644", "100755"}:
            raise ValueError(f"Unsupported entry in FileTree Git tree: {path!r}")
        if path not in {
            "manifest.json",
            "tree.json",
            "coop_info.json",
            ".gitattributes",
        } and not path.startswith(("text/", "blobs/")):
            raise ValueError(f"Unexpected FileTree package path: {path!r}")


def revision_assets(work, ref):
    """Only publish assets reachable from the selected history, including deletions."""
    digests = set()
    # Only inspect revisions that changed pointers or the format version.
    commits = git.git(
        work,
        "rev-list",
        "--full-history",
        ref,
        "--",
        "tree.json",
        "manifest.json",
        capture=True,
    ).splitlines()
    for commit in commits:
        manifest = git.read_json_at_ref(work, "manifest.json", commit)
        _check_format(manifest)
        if manifest["format_version"] == 2:
            entries = git.read_json_at_ref(work, "tree.json", commit)["files"]
            for pointer in entries.values():
                if pointer != "text":
                    check_digest(pointer)
                    digests.add(pointer)
    return sorted(digests)


def check_digest(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value):
        raise ValueError("Invalid FileTree SHA-256 digest")
    return value


def asset_request(coop, uuid, digest, action, payload=None):
    response = coop._send_server_request(
        uri=f"api/v0/file-trees/{UUID(str(uuid))}/assets/{check_digest(digest)}/{action}-url",
        method="POST",
        payload=payload or {},
    )
    coop._resolve_server_response(response)
    return response.json()


def upload(coop, uuid, path, digest, source=None):
    import requests

    actual, md5 = checksums(path)
    if actual != digest:
        raise ValueError(f"FileTree asset hash mismatch for {digest}")
    payload = {"content_md5": md5}
    if source and re.fullmatch(r"[A-Za-z0-9]{1,20}", source.get("suffix") or ""):
        payload["source"] = source
    for attempt in range(2):
        plan = asset_request(coop, uuid, digest, "upload", payload)
        if plan.get("exists"):
            return
        try:
            with path.open("rb") as content:
                FileStore.upload_to_signed_url(
                    plan["url"], content, headers=plan["headers"]
                )
            return
        except requests.HTTPError as exc:
            if exc.response.status_code != 412 or attempt:
                raise


def download(coop, uuid, digest, destination):
    check_digest(digest)
    if destination.exists():
        if checksums(destination)[0] != digest:
            raise ValueError(f"Corrupt local FileTree asset {digest}")
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    plan = asset_request(coop, uuid, digest, "download")
    with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
        staged = Path(tmp) / "asset"
        with staged.open("wb") as stream:
            FileStore.download_from_signed_url(plan["url"], stream)
        if checksums(staged)[0] != digest:
            raise ValueError(f"Downloaded FileTree asset hash mismatch for {digest}")
        staged.replace(destination)


_IMAGE_SUFFIXES = {
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".avif",
    ".svg",
    ".bmp",
    ".ico",
}


def _preview_files(tree, uploaded, stage, coop, uuid):
    """Expose revision-local sources by digest so opening a page needs no Git clone."""
    roots = {
        name
        for name in tree
        if "/" not in name and Path(name).suffix.lower() in {".md", ".markdown"}
    }
    files = []
    for name, value in tree.items():
        content = value.encode("utf-8") if isinstance(value, str) else value
        entry = {"path": name, "size": len(content)}
        files.append(entry)
        kind = "asset"
        if name in roots:
            if isinstance(value, str):
                kind = "markdown"
            else:
                try:
                    content.decode("utf-8")
                except UnicodeDecodeError:
                    pass  # Opaque .md files are downloadable without a text preview.
                else:
                    kind = "markdown"
        elif roots and Path(name).suffix.lower() in _IMAGE_SUFFIXES:
            kind = "image"
        digest = hashlib.sha256(content).hexdigest()
        if digest not in uploaded:
            stage.write_bytes(content)
            upload(coop, uuid, stage, digest)
            uploaded.add(digest)
        entry[kind] = digest
    return files


def publish(tree, coop, uuid):
    """Upload immutable assets before the caller publishes this small JSON manifest.

    Readers rebuild the current revision from the manifest's ``tree`` index and
    these assets. History stays in the owner's package and their Coop Git repo.
    """
    work = tree.git.worktree_path
    with tempfile.TemporaryDirectory() as tmp:
        if work is None:
            from .persistence import _write

            work = Path(tmp) / "repo"
            git.init_package(work)
            _write(work, tree)
            git.commit_paths(work, ".", message="Capture FileTree")
        commit = tree.git.commit or git.head_commit(work)
        if commit != git.head_commit(work):
            raise ValueError(
                "Check out the selected revision before publishing a FileTree"
            )
        store = asset_directory(work)
        hints = store.parent / "sources.json"
        sources = json.loads(hints.read_text()) if hints.exists() else {}
        # Every revision's binary assets, so the owner's history can show them.
        uploaded = set(revision_assets(work, commit))
        for digest in sorted(uploaded):
            upload(coop, uuid, store / digest, digest, sources.get(digest))
        preview = {
            "directories": list(tree.directories),
            "files": _preview_files(
                tree, uploaded, Path(tmp) / "preview-asset", coop, uuid
            ),
        }
        if "SKILL.md" in tree:
            try:
                metadata = tree.skill_metadata()
                preview["skill"] = {
                    key: metadata[key] for key in ("name", "description")
                }
            except ValueError:
                pass
        return {
            "preview": preview,
            "edsl_class_name": "FileTree",
            "file_tree_format": 2,
            "commit": commit,
            "tree": git.read_json_at_ref(work, "tree.json", commit),
        }


def hydrate(work, coop, uuid, refs="HEAD"):
    for digest in revision_assets(work, refs):
        download(coop, uuid, digest, asset_directory(work) / digest)


def _published_digests(manifest):
    """Path to SHA-256 for every file the publisher uploaded, text included."""
    digests = {}
    for entry in manifest["preview"]["files"]:
        found = [entry[k] for k in ("markdown", "image", "asset") if k in entry]
        if len(found) != 1:
            raise ValueError(f"Invalid FileTree preview entry for {entry.get('path')!r}")
        digests[entry["path"]] = check_digest(found[0])
    return digests


def receive(manifest, coop, uuid):
    """The published revision as an unsaved FileTree, like any other pulled object.

    The manifest's ``tree`` is the publisher's committed ``tree.json``, so text
    and opaque files, directories and executable flags match it exactly.
    """
    from .file_tree import FileTree, validate_path

    index = manifest.get("tree")
    if not isinstance(index, dict):
        raise ValueError("This FileTree was published without a tree index. Push it again.")
    published = _published_digests(manifest)
    files = {}
    with tempfile.TemporaryDirectory() as tmp:
        for name, pointer in index["files"].items():
            validate_path(name)
            digest = published.get(name) if pointer == "text" else check_digest(pointer)
            if digest is None or published.get(name) != digest:
                raise ValueError(f"FileTree manifest disagrees about {name!r}")
            staged = Path(tmp) / digest
            download(coop, uuid, digest, staged)
            content = staged.read_bytes()
            files[name] = content.decode("utf-8") if pointer == "text" else content
    return FileTree(
        files, directories=index["directories"], executables=index["executables"]
    )


def hydrate_clone(work, url):
    # The credentialed Coop client always talks to its configured API host.
    from edsl.coop import Coop

    uuid = git.uuid_from_remote_url(url)
    check_checkout(work, "HEAD")
    digests = revision_assets(work, "--all")
    if digests and not uuid:
        raise ValueError(
            "This Git remote contains FileTree pointers. Clone the Coop object or copy its portable .ep package to obtain the assets."
        )
    if uuid:
        coop = Coop()
        hydrate(work, coop, uuid, "--all")
        binding = {"uuid": uuid}
        try:
            # Record Coop's update time so a later push can tell whether
            # someone published since this clone.
            binding.update(dict(coop.get_metadata(uuid)))
        except Exception:
            pass
        (work / ".git" / "edsl-filetree-coop.json").write_text(json.dumps(binding))
