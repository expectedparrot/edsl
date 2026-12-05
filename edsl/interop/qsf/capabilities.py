"""Review findings attached to an imported survey element."""

from dataclasses import dataclass


@dataclass(frozen=True)
class QSFDiagnostic:
    source_id: str
    feature: str
    message: str
    category: str = "import_review"
