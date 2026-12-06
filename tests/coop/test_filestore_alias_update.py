"""Regression for Markdown posts with readable text but no displayable file."""

import json
from unittest.mock import Mock

import pytest
from click.testing import CliRunner
from requests import Response

from edsl.__main__ import app
from edsl.coop import Coop


def response(body, status=200):
    result = Response()
    result.status_code = status
    result._content = json.dumps(body).encode()
    return result


@pytest.mark.parametrize("new_format", [True, False])
@pytest.mark.parametrize("contents", [b"# Revised post\n", b""])
def test_force_push_patches_the_existing_object_with_the_uploaded_file(
    tmp_path, monkeypatch, new_format, contents
):
    post = tmp_path / "article.md"
    post.write_bytes(contents)
    post_uuid = "11111111-2222-4333-8444-555555555555"
    metadata = {
        "uuid": post_uuid,
        "alias_url": "https://example.test/content/alice/post",
        "visibility": "private",
    }
    monkeypatch.setattr(Coop, "get_profile", lambda self: {"username": "alice"})
    monkeypatch.setattr(Coop, "get_metadata", lambda self, alias: metadata)

    sent = {}

    def send(self, uri, method, payload=None, params=None):
        if uri == "api/v0/filestore/upload-url":
            return response(
                {"file_uuid": "revised-file", "upload_url": "https://storage.test/file"}
            )
        if uri == "api/v0/object/push":
            return response({"detail": "already have an object with the alias"}, 409)
        if uri == "api/v0/object/alias/info":
            return response({"uuid": post_uuid, "is_new_format": new_format})
        if uri == "api/v0/object" and method == "PATCH":
            assert params["uuid"] == post_uuid and payload["visibility"] == "private"
            if not new_format:
                sent["object"] = json.loads(payload["json_string"])
            return response({})
        if uri == "api/v0/object/upload-url":
            return response({"signed_url": "https://storage.test/object"})
        assert (
            uri == "api/v0/object/confirm-upload"
            and payload["object_uuid"] == post_uuid
        )
        return response({})

    def upload(url, data, headers):
        if url == "https://storage.test/file":
            sent["file"] = data
        else:
            assert url == "https://storage.test/object"
            sent["object"] = json.loads(data)
        return response({})

    monkeypatch.setattr(Coop, "_send_server_request", send)
    monkeypatch.setattr("edsl.coop.coop.requests.put", upload)
    result = CliRunner().invoke(
        app,
        ["push", str(post), "--alias", "post", "--visibility", "private", "--force"],
    )
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["data"]["coop_info"]["uuid"] == post_uuid
    assert sent["file"] == post.read_bytes()
    assert sent["object"]["base64_string"] == "offloaded"
    gcs = sent["object"]["external_locations"]["gcs"]
    assert gcs["file_uuid"] == "revised-file"
    assert gcs["uploaded"] and gcs["offloaded"]


def test_failed_file_upload_stops_before_patching_an_article(tmp_path, monkeypatch):
    post = tmp_path / "article.md"
    post.write_text("# Revised post")
    send = Mock(
        return_value=response(
            {"file_uuid": "new-file", "upload_url": "https://storage.test/file"}
        )
    )
    monkeypatch.setattr(Coop, "_send_server_request", send)
    monkeypatch.setattr(
        "edsl.coop.coop.requests.put", Mock(return_value=response({}, 503))
    )

    result = CliRunner().invoke(app, ["push", str(post), "--alias", "post", "--force"])
    assert result.exit_code != 0
    assert "FileStore upload failed" in json.loads(result.stdout)["error"]["message"]
    assert [call.kwargs["uri"] for call in send.call_args_list] == [
        "api/v0/filestore/upload-url"
    ]


@pytest.mark.parametrize("force_alias", [False, True])
def test_filetree_updates_publish_assets_for_the_existing_uuid(tmp_path, monkeypatch, force_alias):
    from edsl import FileTree
    from edsl.file_trees import asset_transport

    tree = FileTree({"post.md": "Updated", "plot.png": b"image bytes"})
    object_uuid = "11111111-2222-4333-8444-555555555555"
    manifest = {"edsl_class_name": "FileTree", "files": {"plot.png": {"asset": "uploaded"}}}
    publish = Mock(return_value=manifest)
    monkeypatch.setattr(asset_transport, "publish", publish)
    monkeypatch.setattr(Coop, "get_profile", lambda self: {"username": "alice"})
    monkeypatch.setattr(Coop, "get_metadata", lambda *args: {"uuid": object_uuid})

    def send(self, uri, method, payload=None, params=None):
        if uri == "api/v0/object/push":
            return response({"detail": "already have an object with the alias"}, 409)
        if uri in ("api/v0/object/check-format", "api/v0/object/alias/info"):
            return response({"uuid": object_uuid, "is_new_format": True})
        if uri == "api/v0/object/upload-url":
            assert payload["object_uuid"] == object_uuid
            return response({"signed_url": "https://storage.test/manifest"})
        assert uri in ("api/v0/object", "api/v0/object/confirm-upload")
        return response({})

    upload = Mock(return_value=response({}))
    monkeypatch.setattr(Coop, "_send_server_request", send)
    monkeypatch.setattr("edsl.coop.coop.requests.put", upload)
    coop = Coop(api_key="test-key")
    if force_alias:
        coop.push(tree, alias="post", force=True)
    else:
        coop.patch(object_uuid, value=tree)
    publish.assert_called_once()
    assert publish.call_args.args[:2] == (tree, coop)
    assert str(publish.call_args.args[2]) == object_uuid
    assert json.loads(upload.call_args.kwargs["data"]) == manifest
