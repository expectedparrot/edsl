"""The file-upload cache must not share handles across accounts.

A provider's uploaded-file handle (e.g. a Google ``files/...`` reference) is
scoped to the API key/account that created it. The cache is a process-global
singleton in long-lived workers, so if it keys handles by file content only,
one account's job reuses another account's handle and the provider rejects it
(Google: 403 "You do not have permission to access the File"), failing every
file/image interview for that account.

The fix folds a fingerprint of the uploading key into the cache key. These
tests pin that behaviour without any network: a stub file store records how
many times it was "uploaded".
"""

import asyncio
import os

import pytest

from edsl.scenarios.file_upload_cache import FileUploadCache


class _StubFileStore:
    """Minimal stand-in: the cache only needs these attributes + the async
    upload hook. Each upload returns a distinct handle and counts the call."""

    def __init__(self, content="abc", mime="image/png"):
        self.base64_string = content
        self.mime_type = mime
        self.external_locations = {}
        self.upload_count = 0

    async def async_upload_google(self):
        self.upload_count += 1
        # A real provider handle is scoped to the uploading account, so encode
        # the current key: two accounts uploading the same bytes get distinct
        # handles.
        key = os.getenv("GOOGLE_API_KEY", "none")
        return {"name": f"files/{key}-{self.upload_count}"}


def _fresh_cache():
    cache = FileUploadCache()
    cache.reset()  # singleton — clear state between tests
    return cache


def test_account_fingerprint_differs_by_key(monkeypatch):
    cache = _fresh_cache()
    monkeypatch.setenv("GOOGLE_API_KEY", "key-A")
    fp_a = cache._account_fingerprint("google")
    monkeypatch.setenv("GOOGLE_API_KEY", "key-B")
    fp_b = cache._account_fingerprint("google")
    assert fp_a and fp_b and fp_a != fp_b
    # non-reversible: the raw key never appears in the fingerprint
    assert "key-A" not in fp_a and "key-B" not in fp_b


def test_missing_key_is_stable_bucket(monkeypatch):
    cache = _fresh_cache()
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    assert cache._account_fingerprint("google") == "nokey"


def test_handle_not_shared_across_accounts(monkeypatch):
    """The core regression: account B must NOT receive account A's handle."""
    cache = _fresh_cache()

    # Account A uploads the file.
    monkeypatch.setenv("GOOGLE_API_KEY", "key-A")
    fs_a = _StubFileStore()
    res_a = asyncio.run(cache.get_or_upload(fs_a, service="google"))
    assert fs_a.upload_count == 1

    # Account B requests the SAME content — must not reuse A's handle; it
    # uploads under its own key instead.
    monkeypatch.setenv("GOOGLE_API_KEY", "key-B")
    fs_b = _StubFileStore()
    res_b = asyncio.run(cache.get_or_upload(fs_b, service="google"))
    assert fs_b.upload_count == 1, "account B wrongly reused a cached handle"
    assert res_a["name"] != res_b["name"]


def test_same_account_still_caches(monkeypatch):
    """Within one account, identical content is still uploaded only once."""
    cache = _fresh_cache()
    monkeypatch.setenv("GOOGLE_API_KEY", "key-A")
    fs1 = _StubFileStore()
    asyncio.run(cache.get_or_upload(fs1, service="google"))
    fs2 = _StubFileStore()  # same content/mime
    res2 = asyncio.run(cache.get_or_upload(fs2, service="google"))
    assert fs2.upload_count == 0, "same-account cache hit should skip re-upload"
    assert res2["name"] == "files/key-A-1"
