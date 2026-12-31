"""Static browser destinations for an authored survey completion."""

from typing import Annotated
from urllib.parse import urlsplit

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, HttpUrl


def static_https_url(value: str) -> str:
    """Validate the browser destination, preserving the author's path and query."""
    if not value.lower().startswith("https://") or any(
        char.isspace() or ord(char) < 32 or ord(char) == 127 or char in "\\{}" for char in value
    ):
        raise ValueError("A completion destination must be a static absolute HTTPS URL.")
    parts = urlsplit(value)
    if not parts.hostname or "@" in parts.netloc:
        raise ValueError("A completion destination must have a host without credentials.")
    HttpUrl(value)
    return value


StaticHttpsUrl = Annotated[str, AfterValidator(static_https_url)]


class CompletionRedirects(BaseModel):
    model_config = ConfigDict(extra="forbid")

    default_url: StaticHttpsUrl | None = None
    by_question: dict[str, StaticHttpsUrl | None] = Field(default_factory=dict)
