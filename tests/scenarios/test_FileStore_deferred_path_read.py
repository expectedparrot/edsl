"""Security: FileStore.path must not perform a deferred arbitrary-file read.

The deserialization-time fix (#3006) stops FileStore.from_dict from reading a
server path. But the attacker `path` survives as metadata, and the `.path`
property used to return it whenever the file existed on disk -- so the first
downstream `.path` access (upload, image handling, re-encode) read an
arbitrary server file. These tests pin the follow-up fix: a FileStore
reconstructed from a dict is served only from inline content, never from a
pre-existing path carried in the (untrusted) dict.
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


def test_path_refuses_untrusted_path_on_contentless_deserialized_object():
    """A content-less deserialized FileStore must not open its stored path."""
    with tempfile.TemporaryDirectory() as tmp:
        secret_path = _write(tmp, "TOP SECRET SERVER CONTENT")
        fs = FileStore.from_dict(
            {
                "path": secret_path,
                "base64_string": None,
                "binary": False,
                "suffix": "txt",
                "mime_type": "text/plain",
                "external_locations": {},
                "extracted_text": None,
            }
        )
        with pytest.raises(ValueError):
            _ = fs.path  # must not return secret_path / read the file


def test_deserialized_with_inline_content_is_served_from_a_tempfile():
    """Legitimate round-trip (with base64) still yields a usable path, but not
    the original on-disk path."""
    with tempfile.TemporaryDirectory() as tmp:
        real_path = _write(tmp, "legit content")
        restored = FileStore.from_dict(FileStore(real_path).to_dict())
        served = restored.path
        assert served != real_path
        with open(served) as f:
            assert f.read() == "legit content"


def test_local_construction_still_returns_the_real_path():
    """Building from a real local path in-process is unchanged (trusted)."""
    with tempfile.TemporaryDirectory() as tmp:
        real_path = _write(tmp, "local content")
        fs = FileStore(real_path)
        assert fs.path == real_path


if __name__ == "__main__":
    import sys

    sys.exit(pytest.main([__file__, "-v"]))
