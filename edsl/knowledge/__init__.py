"""Knowledge bases: evidence-backed, versioned records of facts about entities."""

from .knowledge_base import KnowledgeBase
from .ledger.errors import KnowledgeBaseError

__all__ = ["KnowledgeBase", "KnowledgeBaseError"]
