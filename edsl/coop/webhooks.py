"""Verify the webhooks a human survey callback sends.

A callback with a webhook route POSTs a JSON body signed in the Standard Webhooks
format: the ``webhook-id``, ``webhook-timestamp`` and ``webhook-signature``
headers, with the route's ``whsec_`` signing secret. ``verify_webhook`` checks a
received request and returns its parsed body::

    from edsl.coop import verify_webhook, WebhookVerificationError

    try:
        event = verify_webhook(request.body, request.headers, secret)
    except WebhookVerificationError:
        return 400
    if already_handled(event["event_id"]):  # retries resend the same event
        return 200
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import time
from typing import Any, Mapping, Optional, Union

SECRET_PREFIX = "whsec_"
DEFAULT_TOLERANCE_SECONDS = 5 * 60


class WebhookVerificationError(ValueError):
    """The request is not a correctly signed, current webhook from this route."""


def _header(headers: Mapping[str, str], name: str) -> str:
    for key, value in headers.items():
        if key.lower() == name:
            return value
    raise WebhookVerificationError(f"Missing {name} header.")


def _signature(secret: str, message_id: str, timestamp: str, body: bytes) -> bytes:
    try:
        key = base64.b64decode(secret.removeprefix(SECRET_PREFIX), validate=True)
    except (binascii.Error, ValueError):
        raise WebhookVerificationError("The signing secret is not valid.") from None
    signed = f"{message_id}.{timestamp}.".encode() + body
    return hmac.new(key, signed, hashlib.sha256).digest()


def verify_webhook(
    body: Union[bytes, str],
    headers: Mapping[str, str],
    secret: str,
    *,
    tolerance_seconds: int = DEFAULT_TOLERANCE_SECONDS,
    now: Optional[float] = None,
) -> dict[str, Any]:
    """Check a received webhook's signature and age, then return its JSON body.

    Parameters:
        body: The raw request body, exactly as received. Re-serialized JSON
            won't match the signature.
        headers: The request headers; names are matched case-insensitively.
        secret: The webhook route's ``whsec_`` signing secret.
        tolerance_seconds: How far the ``webhook-timestamp`` may be from now,
            either way, which limits replays of an intercepted request.
        now: The current Unix time, for testing.

    Raises:
        WebhookVerificationError: a header is missing, the timestamp is outside
            the tolerance, no signature matches, or the body isn't a JSON object.
    """
    raw = body.encode() if isinstance(body, str) else body
    message_id = _header(headers, "webhook-id")
    timestamp = _header(headers, "webhook-timestamp")
    signatures = _header(headers, "webhook-signature")

    try:
        sent_at = int(timestamp)
    except ValueError:
        raise WebhookVerificationError("Invalid webhook-timestamp header.") from None
    current = time.time() if now is None else now
    if abs(current - sent_at) > tolerance_seconds:
        raise WebhookVerificationError("The webhook timestamp is too old or too new.")

    expected = _signature(secret, message_id, timestamp, raw)
    for entry in signatures.split():
        version, _, value = entry.partition(",")
        if version != "v1":
            continue
        try:
            candidate = base64.b64decode(value, validate=True)
        except (binascii.Error, ValueError):
            continue
        if hmac.compare_digest(candidate, expected):
            break
    else:
        raise WebhookVerificationError("No webhook signature matches.")

    try:
        event = json.loads(raw)
    except ValueError:
        raise WebhookVerificationError("The webhook body is not JSON.") from None
    if not isinstance(event, dict):
        raise WebhookVerificationError("The webhook body is not a JSON object.")
    return event
