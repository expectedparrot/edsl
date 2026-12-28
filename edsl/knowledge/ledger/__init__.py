"""The knowledge base ledger: immutable, evidence-backed transactions in a Git-friendly directory.

Ported from Epiq's ledger core (expectedparrot/epiq, commit 8a3d2a5). The transaction
format, canonical JSON and digests are unchanged, so ledgers written by either read in
the other; only the project file (``knowledge.toml``) and the projection directory
(``.knowledge/``) are named differently. Module names follow Epiq's to keep later syncs
simple.

Changes from Epiq, to carry over when syncing:

- ``_compat.py``: Python 3.10 and Windows support (TOML, UTC, fractional seconds,
  locks, directory fsync).
- ``ledger``: ``seeded_ids`` for reproducible example IDs; transaction and operation
  IDs must use the ULID alphabet, since they become file names.
- ``LedgerRepository`` caches parsed transactions per process (files are immutable),
  so a write reads only new files instead of the whole ledger several times;
  ``validate()`` and a forced projection rebuild clear the cache and re-verify all.
- ``ledger_values`` (from Epiq's original store): claim values are checked against the
  question's type, cardinality and reference targets when written
  (``LedgerDatabase._checked_claims``), never when the projection is rebuilt.
- ``ledger_view``: ``claims``/``matrix`` take ``valid_at`` and ``known_at``; claims
  report ``valid_to`` and ``closed``; entities report ``aliases`` and ``merged_into``;
  ``matrix`` folds merged entities into their destination; ``conflicts`` (and the
  diagnostics) include computed ``competing_values``.
- ``ledger_exports``: no EDSL writer (``KnowledgeBase`` builds EDSL objects), plus
  ``projection_records``; competing references stay separate and ambiguous column
  names are refused. The html export (``ledger_html``) takes ``valid_at`` and
  ``known_at``, shows the date view in its subtitle, and labels empty cells as having
  no claim valid at that date.
"""

from .errors import KnowledgeBaseError
from .ledger_api import LedgerDatabase, open_ledger

__all__ = ["KnowledgeBaseError", "LedgerDatabase", "open_ledger"]
