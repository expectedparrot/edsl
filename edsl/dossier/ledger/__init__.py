"""The dossier ledger: immutable, evidence-backed transactions in a Git-friendly directory.

Ported from Epiq's ledger core (expectedparrot/epiq, commit 8a3d2a5). The transaction
format, canonical JSON and digests are unchanged, so ledgers written by either read in
the other; only the project file (``dossier.toml``) and the projection directory
(``.dossier/``) are named differently. Module names follow Epiq's to keep later syncs
simple.

Changes from Epiq, to carry over when syncing:

- ``_compat.py``: Python 3.10 and Windows support (TOML, UTC, fractional seconds, locks).
- ``ledger.seeded_ids``: reproducible IDs for examples.
- ``ledger_view.claims``/``matrix`` take ``valid_at`` and ``known_at``, and claims
  report ``valid_to`` and ``closed``.
- ``ledger_exports``: no HTML or EDSL writers (``Dossier`` builds EDSL objects), plus
  ``projection_records``.
"""

from .errors import DossierError
from .ledger_api import LedgerDatabase, open_ledger

__all__ = ["DossierError", "LedgerDatabase", "open_ledger"]
