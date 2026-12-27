"""The Expected Parrot key saved for this user account by signing in.

Used only when neither a project's .env nor the environment supplies a key.
Keys are stored by site, so one site's key is never sent to another.
"""

import json
import os
import tempfile
from pathlib import Path
from typing import Optional

import platformdirs

KEY_VAR = "EXPECTED_PARROT_API_KEY"
# Names the site whose saved key is in KEY_VAR. Child processes inherit both, and
# use this to tell a saved key from one the user set.
_SITE_VAR = "EDSL_ACCOUNT_KEY_SITE"


def path() -> Path:
    return Path(platformdirs.user_config_dir("edsl")) / "credentials.json"


def _read() -> dict:
    try:
        keys = json.loads(path().read_text(encoding="utf-8"))["keys"]
        return keys if isinstance(keys, dict) else {}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def _write(keys: dict) -> None:
    target = path()
    target.parent.mkdir(parents=True, exist_ok=True)
    # mkstemp creates the file readable only by this user.
    descriptor, temporary = tempfile.mkstemp(dir=target.parent, prefix=".credentials-")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as file:
            json.dump({"keys": keys}, file, indent=2)
        os.replace(temporary, target)
    except BaseException:
        os.unlink(temporary)
        raise


def load(url: str) -> Optional[str]:
    """Return the key saved for ``url``, if any."""
    return _read().get(url.rstrip("/")) or None


def save(url: str, api_key: str) -> Path:
    """Save the key for ``url`` and use it in this process."""
    _write({**_read(), url.rstrip("/"): api_key})
    _use(url, api_key)
    return path()


def delete(url: str) -> bool:
    """Forget the key saved for ``url``. Return whether there was one."""
    keys = _read()
    if in_use():
        _stop_using()
    if keys.pop(url.rstrip("/"), None) is None:
        return False
    _write(keys)
    return True


def in_use() -> bool:
    """Whether the key in the environment came from this file."""
    site = os.environ.get(_SITE_VAR)
    return bool(site) and os.environ.get(KEY_VAR) == load(site)


def activate(url: str) -> None:
    """Put the key saved for ``url`` in the environment unless one is already set."""
    # A parent process may have loaded a key for a different site.
    if in_use():
        _stop_using()
    os.environ.pop(_SITE_VAR, None)
    if not os.environ.get(KEY_VAR):
        api_key = load(url)
        if api_key:
            _use(url, api_key)


def _use(url: str, api_key: str) -> None:
    os.environ[KEY_VAR] = api_key
    os.environ[_SITE_VAR] = url.rstrip("/")


def _stop_using() -> None:
    os.environ.pop(KEY_VAR, None)
    os.environ.pop(_SITE_VAR, None)
