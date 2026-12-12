"""Security: FileStore.from_dict must be side-effect-free.

Deserializing a dict that merely *looks like* a FileStore (carries both
``base64_string`` and ``path``) must never make the process read a local file
off ``path`` or fetch a URL ``path``. See security-audit/filestore-deser and
ep-working-group #64.
"""
import os
import tempfile

import pytest

from edsl.scenarios.file_store import FileStore


def _write(tmp, text):
    p = os.path.join(tmp, "secret.txt")
    with open(p, "w") as f:
        f.write(text)
    return p


def test_from_dict_does_not_read_path_when_base64_is_none():
    """A dict with base64_string=None + a real local path must NOT be read."""
    with tempfile.TemporaryDirectory() as tmp:
        secret_path = _write(tmp, "TOP SECRET SERVER CONTENT")
        malicious = {
            "path": secret_path,
            "base64_string": None,
            "binary": False,
            "suffix": "txt",
            "mime_type": "text/plain",
            "external_locations": {},
            "extracted_text": None,
        }
        fs = FileStore.from_dict(malicious)
        # The path survives as inert metadata, but no bytes were read.
        assert fs.data["path"] == secret_path
        assert fs.base64_string is None
        assert fs.extracted_text is None
        # The secret must appear nowhere in the deserialized object.
        assert "TOP SECRET" not in str(fs.data.get("base64_string"))
        assert "TOP SECRET" not in str(fs.data.get("extracted_text"))


def test_from_dict_does_not_fetch_url_path():
    """A URL path must not be fetched during deserialization (SSRF guard)."""
    malicious = {
        "path": "http://169.254.169.254/latest/meta-data/",
        "base64_string": None,
        "binary": False,
        "suffix": "txt",
        "mime_type": "text/plain",
        "external_locations": {},
        "extracted_text": None,
    }
    # Must not raise, hang, or perform a network call. If from_url were invoked
    # this would attempt a real request; with the guard it returns immediately.
    fs = FileStore.from_dict(malicious)
    assert fs.data["path"] == "http://169.254.169.254/latest/meta-data/"
    assert fs.base64_string is None


def test_from_dict_preserves_legitimate_inline_content():
    """A normally-serialized FileStore round-trips unchanged (no regression)."""
    with tempfile.TemporaryDirectory() as tmp:
        p = _write(tmp, "hello world")
        original = FileStore(p)  # real construction DOES read the file
        assert original.base64_string  # inline bytes present
        d = original.to_dict()
        restored = FileStore.from_dict(d)
        assert restored.base64_string == original.base64_string
        assert restored.extracted_text == original.extracted_text
        # content is recoverable from the inline bytes, no disk access needed
        assert restored.text == "hello world"


def test_direct_construction_from_path_still_reads():
    """Constructing from a real path (user intent) is unchanged."""
    with tempfile.TemporaryDirectory() as tmp:
        p = _write(tmp, "direct content")
        fs = FileStore(p)
        assert fs.base64_string  # was read and encoded
        assert fs.text == "direct content"


def test_offloaded_sentinel_is_not_a_read():
    """base64_string == 'offloaded' is a non-None sentinel; no path read."""
    with tempfile.TemporaryDirectory() as tmp:
        secret_path = _write(tmp, "SHOULD NOT BE READ")
        d = {
            "path": secret_path,
            "base64_string": "offloaded",
            "binary": False,
            "suffix": "txt",
            "mime_type": "text/plain",
            "external_locations": {},
            "extracted_text": None,
        }
        fs = FileStore.from_dict(d)
        assert fs.base64_string == "offloaded"
        assert "SHOULD NOT" not in str(fs.extracted_text)


if __name__ == "__main__":
    import sys

    sys.exit(pytest.main([__file__, "-v"]))
