"""Readable aliases for objects pushed without one.

Without an alias, Coop picks three random words, as in
``/content/<username>/nuclear-ascent-apex``.
"""

from __future__ import annotations

import re
import secrets
import unicodedata
from typing import Optional

MAX_LENGTH = 50  # Before the random characters.
# Default names, which say nothing about the object.
GENERIC = {
    "agent", "agent-list", "agents", "file-tree", "job", "jobs", "new-survey",
    "object", "result", "results", "scenario", "scenario-list", "scenarios",
    "survey", "untitled",
}


def suggested_alias(name: Optional[str]) -> Optional[str]:
    """Return an alias based on ``name``, or None to let Coop pick one.

    It ends in random characters because anyone who has the link can open an
    unlisted object, so a title alone must not be enough to find it. That holds
    for every object, since its visibility can change after the push.

    >>> suggested_alias("How did we do?").startswith("how-did-we-do-")
    True
    >>> suggested_alias("New survey") is None
    True
    """
    text = unicodedata.normalize("NFKD", name or "")
    text = "".join(c for c in text if not unicodedata.combining(c))
    if any(c.isalnum() and not c.isascii() for c in text):
        return None  # Dropping these letters could leave a misleading name.
    text = re.sub(r"['\u2019]", "", text.lower())
    alias = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    if len(alias) > MAX_LENGTH:
        whole_words = alias[: MAX_LENGTH + 1].rpartition("-")[0]
        alias = whole_words or alias[:MAX_LENGTH]
    if not alias or alias in GENERIC:
        return None
    return f"{alias}-{secrets.token_hex(4)}"
