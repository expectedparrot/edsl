"""Register an offline snapshot and obtain its upload-only credential at export."""

import re

import requests

from edsl.coop import Coop


class PairingError(RuntimeError):
    """Coopr could not pair the snapshot for uploads."""


class PairingAuthError(PairingError):
    """The researcher needs permission to register this snapshot."""


def pair_snapshot(spec):
    coop = Coop(interactive=False)
    if not coop.has_api_key:
        raise PairingAuthError(
            "Sign in with ep auth login before exporting with --sync."
        )
    # This origin also becomes the browser's connect-src policy.
    origin = coop.api_url.rstrip("/")
    if not re.fullmatch(
        r"https://[a-zA-Z0-9.-]+(?::[0-9]+)?|http://(?:localhost|127\.0\.0\.1)(?::[0-9]+)?",
        origin,
    ):
        raise PairingError(
            "Sync pairing requires an HTTPS API origin or a local development server."
        )
    endpoint = origin + "/api/v0/offline-survey-sync"
    try:
        response = requests.post(
            endpoint + "/grants",
            headers=coop.headers,
            json=spec,
            timeout=30,
            allow_redirects=False,
        )
    except requests.RequestException:
        raise PairingError(
            "Could not reach the Coopr survey pairing service."
        ) from None
    if response.status_code in (401, 403):
        raise PairingAuthError(
            "Coopr did not authorize this account to pair the survey."
        )
    if response.status_code not in (200, 201):
        raise PairingError(
            f"Coopr survey pairing returned HTTP {response.status_code}."
        )
    try:
        grant = response.json()
    except ValueError:
        grant = None
    if (
        not isinstance(grant, dict)
        or grant.get("protocol") != "edsl.offline-sync.v1"
        or any(grant.get(key) != spec[key] for key in ("survey_id", "survey_version"))
    ):
        raise PairingError("Coopr returned an invalid grant for this survey snapshot.")
    token = grant.get("upload_token")
    if (
        not isinstance(token, str)
        or not re.fullmatch(r"ep_offline_[A-Za-z0-9_-]{32,}", token)
        or token == coop.api_key
    ):
        raise PairingError("Coopr did not return a survey upload credential.")
    return endpoint, token
