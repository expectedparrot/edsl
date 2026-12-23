"""Dossiers: evidence-backed, versioned records of facts about entities."""

from .dossier import Dossier
from .ledger.errors import DossierError

__all__ = ["Dossier", "DossierError"]
