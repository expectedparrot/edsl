"""The dossier ledger: immutable, evidence-backed transactions in a Git-friendly directory.

Ported from Epiq's ledger core (expectedparrot/epiq, commit 8a3d2a5). The transaction
format, canonical JSON and digests are unchanged, so ledgers written by either read in
the other; only the project file (``dossier.toml``) and the projection directory
(``.dossier/``) are named differently. Module names follow Epiq's to keep later syncs
simple.
"""

from .errors import DossierError
from .ledger_api import LedgerDatabase, open_ledger

__all__ = ["DossierError", "LedgerDatabase", "open_ledger"]
