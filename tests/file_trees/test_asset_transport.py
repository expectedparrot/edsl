import base64
import hashlib
import json
from uuid import uuid4

import pytest
from edsl import FileStore, FileTree
from edsl.base import git_package as git
from edsl.file_trees import asset_transport as transfer


class MemoryCoop:
    def __init__(self, owner, backend):
        self.owner = owner
        self.backend = backend

    def _send_server_request(self, *, uri, method, payload):
        _, uuid, _, digest, action = uri.split("/")[-5:]
        key = f"{uuid}/{digest}"
        if action == "upload-url" and not self.owner:
            raise PermissionError("owner required")
        return Reply({"exists": key in self.backend, "url": key, "headers": {}})

    def _resolve_server_response(self, response):
        pass


class Reply(dict):
    def json(self):
        return self


def test_shared_clone_hydrates_old_images_and_skips_reuploads(tmp_path, monkeypatch):
    backend = {}
    owner, reader = MemoryCoop(True, backend), MemoryCoop(False, backend)
    uuid = str(uuid4())
    writes = []

    def put(url, stream, **kwargs):
        writes.append(url)
        backend[url] = stream.read()

    monkeypatch.setattr(FileStore, "upload_to_signed_url", staticmethod(put))
    monkeypatch.setattr(
        FileStore,
        "download_from_signed_url",
        staticmethod(lambda url, dest: dest.write(backend[url])),
    )
    package = tmp_path / "alice.ep"

    def save(image):
        tree = FileTree({"post.md": "![chart](chart.png)", "chart.png": image})
        tree.save(package)
        return tree

    first = save(b"first")
    first_commit = first.git.commit
    first_manifest = transfer.publish(first, owner, uuid)
    second = save(b"second")
    manifest = transfer.publish(second, owner, uuid)
    assert manifest["commit"] == second.git.commit
    assert manifest["preview"]["files"] == [
        {
            "path": "chart.png",
            "size": 6,
            "image": hashlib.sha256(b"second").hexdigest(),
        },
        {
            "path": "post.md",
            "size": len(second["post.md"]),
            "markdown": hashlib.sha256(second["post.md"].encode()).hexdigest(),
        },
    ]
    with pytest.raises(ValueError, match="diverged"):
        transfer.publish(first, owner, uuid, previous=second.git.commit)
    assert writes.count(uuid + "/" + hashlib.sha256(b"first").hexdigest()) == 1
    clone = tmp_path / "bob.ep"
    restored = transfer.restore(manifest, reader, uuid, clone)
    assert restored["chart.png"] == b"second"
    older = transfer.restore(first_manifest, reader, uuid, tmp_path / "first.ep")
    assert older.git.commit == first_commit
    transfer.merge_published(older.git, restored)
    assert older["chart.png"] == b"second"
    backend.clear()
    assert FileTree.git.load(clone, ref=first_commit)["chart.png"] == b"first"


def test_root_documents_and_text_images_publish_by_digest(tmp_path, monkeypatch):
    tree = FileTree(
        {
            "README.MARKDOWN": "![diagram](figures/diagram.svg)",
            "second.md": b"# Second",
            "figures/diagram.svg": "<svg/>",
            "notes/nested.md": "internal notes",
            "opaque.md": b"\xff",
        },
        directories=["empty"],
    )
    assets = {}
    uuid = str(uuid4())
    monkeypatch.setattr(
        FileStore,
        "upload_to_signed_url",
        staticmethod(lambda url, stream, **kwargs: assets.update({url: stream.read()})),
    )
    manifest = transfer.publish(tree, MemoryCoop(True, assets), uuid)
    entries = {entry["path"]: entry for entry in manifest["preview"]["files"]}
    for name, field in [
        ("README.MARKDOWN", "markdown"),
        ("second.md", "markdown"),
        ("figures/diagram.svg", "image"),
    ]:
        data = assets[f"{uuid}/{entries[name][field]}"]
        assert hashlib.sha256(data).hexdigest() == entries[name][field]
    assert manifest["preview"]["directories"] == ["empty", "figures", "notes"]
    for path in ("notes/nested.md", "opaque.md"):
        digest = entries[path]["asset"]
        value = tree[path]
        assert assets[f"{uuid}/{digest}"] == (
            value.encode() if isinstance(value, str) else value
        )


def test_corrupt_transfer_leaves_destination_intact(tmp_path, monkeypatch):
    uuid = str(uuid4())
    monkeypatch.setattr(
        FileStore,
        "download_from_signed_url",
        staticmethod(lambda url, dest: dest.write(b"bad")),
    )
    out = tmp_path / "wrong.ep"
    out.write_bytes(b"previous")
    with pytest.raises(ValueError, match="hash mismatch"):
        transfer.restore({"history": "a" * 64}, MemoryCoop(False, {}), uuid, out)
    assert out.read_bytes() == b"previous"


def test_offloaded_input_is_resolved_only_on_content_access(monkeypatch, tmp_path):
    calls = []

    def restore(store):
        calls.append(store.suffix)
        store.base64_string = base64.b64encode(b"\x00asset").decode()

    monkeypatch.setattr(FileStore, "_restore_from_gcs", restore)
    store = FileStore(
        "old.bin",
        base64_string="offloaded",
        extracted_text="",
        external_locations={"gcs": {"file_uuid": str(uuid4())}},
    )
    tree = FileTree({"dir/a": store})
    assert list(tree) == ["dir/a"] and calls == []
    tree.materialize(tmp_path / "portable")
    assert (
        calls == ["bin"] and (tmp_path / "portable/dir/a").read_bytes() == b"\x00asset"
    )
    assert store.base64_string == "offloaded"


def test_v1_package_remains_readable_after_next_save(tmp_path):
    work = tmp_path / "legacy"
    git.init_package(work)
    payload = b"legacy"
    digest = hashlib.sha256(payload).hexdigest()
    (work / "blobs").mkdir()
    (work / "blobs" / digest).write_bytes(payload)
    (work / "tree.json").write_text(
        json.dumps({"files": {"asset": digest}, "directories": [], "executables": []})
    )
    git.write_manifest_dict(
        work,
        {
            "object_type": "FileTree",
            "format": "edsl.file_tree.git_package",
            "format_version": 1,
        },
    )
    git.commit_paths(work, ".", message="legacy")
    first = git.head_commit(work)
    path = tmp_path / "legacy.ep"
    git.pack_package_archive(work, path, package_suffix=".ep")
    assert FileTree.load(path)["asset"] == payload
    FileTree({"asset": b"new"}).save(path)
    assert FileTree.git.load(path, ref=first)["asset"] == payload
    assert FileTree.load(path)["asset"] == b"new"


def test_ep_push_shared_clone_and_pull(tmp_path, monkeypatch):
    """Exercise the normal command path with the Coop and GCS boundaries in memory."""
    from click.testing import CliRunner
    from edsl.__main__ import app
    from edsl.coop import Coop
    import requests

    uuid = str(uuid4())
    owner = True
    assets = {}
    published = {}
    metadata = {"uuid": uuid, "alias": "post", "object_type": "file_tree"}

    class Response(Reply):
        status_code = 200
        text = ""
        headers = {}

    def send(self, uri, method, payload=None, params=None, **kwargs):
        if "/assets/" in uri:
            return MemoryCoop(owner, assets)._send_server_request(
                uri=uri, method=method, payload=payload
            )
        routes = {
            "api/v0/object/push": {
                "object_uuid": uuid,
                "signed_url": "manifest",
                "alias": "post",
                "owner_username": "alice",
            },
            "api/v0/object/upload-url": {
                "signed_url": "manifest",
                "file_tree_commit": published.get("commit"),
            },
            "api/v0/object/check-format": {"is_new_format": True},
            "api/v0/object/pull": {
                "signed_url": "manifest",
                "object_type": "file_tree",
            },
            "api/v0/object/confirm-upload": {"success": True},
            "api/v0/object": {
                "json_string": json.dumps(published),
                "object_type": "file_tree",
            },
        }
        return Response(routes[uri])

    def put(url, data, headers):
        assert url == "manifest"
        published.update(json.loads(data))
        return Response()

    monkeypatch.setattr(Coop, "_send_server_request", send)
    monkeypatch.setattr(Coop, "_resolve_server_response", lambda *args: None)
    monkeypatch.setattr(Coop, "get_metadata", lambda *args: metadata)
    monkeypatch.setattr(requests, "put", put)
    monkeypatch.setattr(requests, "get", lambda url: Response(published))
    monkeypatch.setattr(
        FileStore,
        "upload_to_signed_url",
        staticmethod(lambda url, stream, **kw: assets.update({url: stream.read()})),
    )
    monkeypatch.setattr(
        FileStore,
        "download_from_signed_url",
        staticmethod(lambda url, stream: stream.write(assets[url])),
    )

    def cli(*args):
        result = CliRunner().invoke(app, [str(x) for x in args])
        assert result.exit_code == 0, result.output
        return json.loads(result.output)["data"]

    package, clone = tmp_path / "alice.ep", tmp_path / "bob.ep"
    first = FileTree({"post.md": "![chart](a.png)", "a.png": b"old"}).save(package)[
        "commit"
    ]
    assert cli("push", package)["commit"] == first
    owner = False
    assert cli("clone", uuid, "--path", clone)["commit"] == first
    owner = True
    second = FileTree({"post.md": "![chart](a.png)", "a.png": b"new"}).save(package)[
        "commit"
    ]
    assert cli("push", package)["commit"] == second
    owner = False
    assert cli("pull", clone)["commit"] == second
    assets.clear()
    assert FileTree.load(clone)["a.png"] == b"new"
    assert FileTree.git.load(clone, ref=first)["a.png"] == b"old"
