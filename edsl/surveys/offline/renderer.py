"""Load the pinned Coopr respondent renderer for a self-contained interview page."""

import hashlib
import json
from pathlib import Path

import requests

from edsl.cli_shared import private_output
from edsl.config import cache_dir

RELEASE = "1.0.0"
MANIFEST_SHA256 = "e3f1321a5cf45c88037ccf0074511eb7c5915d9fa84ce4d51190a2a02f337258"
FILES = {
    "app.respond.js.gz",
    "app.respond.css.gz",
    "app.jakarta.ttf",
    "app.jakarta.LICENSE",
}


class RendererError(RuntimeError):
    """The pinned release could not be obtained or verified."""


def _download(name, limit):
    from edsl.coop import Coop

    origin = Coop(interactive=False).api_url.rstrip("/")
    url = f"{origin}/api/v0/fieldwork/renderers/{RELEASE}/{name}"
    try:
        with requests.get(
            url, stream=True, timeout=(5, 30), allow_redirects=False
        ) as response:
            if response.status_code != 200:
                raise RendererError(
                    f"Renderer {RELEASE}: {name} returned HTTP {response.status_code}."
                )
            body = bytearray()
            for chunk in response.iter_content(64 * 1024):
                if len(body) + len(chunk) > limit:
                    raise RendererError(
                        f"Renderer {RELEASE}: {name} exceeds its size limit."
                    )
                body.extend(chunk)
            return bytes(body)
    except requests.RequestException as exc:
        raise RendererError(
            f"Could not download Coopr renderer {RELEASE}. Connect to EP to prepare the first export."
        ) from exc


def load_renderer(release_dir=None):
    """Read verified local assets on Coopr, or populate EDSL's verified export cache."""
    directory = (
        Path(release_dir)
        if release_dir is not None
        else Path(cache_dir) / "offline-renderers" / RELEASE
    )

    def verified(name, sha256, limit):
        path = directory / name
        if path.is_file() and path.stat().st_size <= limit:
            data = path.read_bytes()
            if hashlib.sha256(data).hexdigest() == sha256:
                return data
        if release_dir is not None:
            raise RendererError(f"Missing or corrupt {name} in renderer {RELEASE}.")
        data = _download(name, limit)
        if hashlib.sha256(data).hexdigest() != sha256:
            raise RendererError(f"Renderer {RELEASE}: SHA-256 mismatch for {name}.")
        with private_output(path) as temporary:
            temporary.write_bytes(data)
        return data

    manifest = json.loads(verified("manifest.json", MANIFEST_SHA256, 64 * 1024))
    if (
        manifest["release"] != RELEASE
        or manifest["renderer_contract"] != 2
        or manifest["archive_contract"] != 2
        or set(manifest["assets"]) != FILES
    ):
        raise RendererError("Incompatible offline renderer manifest.")
    assets = {}
    for name, entry in manifest["assets"].items():
        if entry["url"] != name:
            raise RendererError(f"Unexpected asset URL for {name}.")
        assets[name] = verified(name, entry["sha256"], entry["size"])
        if len(assets[name]) != entry["size"]:
            raise RendererError(f"Size mismatch for {name}.")
    return assets
