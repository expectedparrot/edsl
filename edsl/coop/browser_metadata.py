"""Browser observations collected when a respondent submits a named Humanize page."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints


BrowserField = Literal[
    "browser",
    "version",
    "operating_system",
    "screen_resolution",
    "flash_version",
    "java_support",
    "user_agent",
]
Name = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)
]


class BrowserMetadataCapture(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,79}$")]
    # A question or group name, according to the survey's presentation setting.
    page: Name
    fields: Annotated[dict[BrowserField, Name], Field(min_length=1)]
    shared_across_pages: Literal[True] | None = None
    user_agent_field: Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,79}$")] | None = None

    @property
    def storage_name(self) -> str:
        return f"browser_metadata_{self.key}"


def validate_capture_names(captures):
    keys = {}
    pages = set()
    columns = set()
    for capture in captures:
        if capture.user_agent_field and "user_agent" not in capture.fields:
            raise ValueError("User-agent routing requires a declared user_agent capture.")
        if capture.shared_across_pages and capture.user_agent_field:
            raise ValueError("A shared browser capture cannot route on user agent.")
        prior = keys.get(capture.key)
        site = (capture.key, capture.page)
        if prior and (not prior.shared_across_pages or not capture.shared_across_pages
                      or prior.fields != capture.fields or site in pages):
            raise ValueError(f"Repeated browser metadata key {capture.key!r}")
        pages.add(site)
        if prior:
            continue
        keys[capture.key] = capture
        for column in capture.fields.values():
            if column in columns:
                raise ValueError(f"Repeated browser metadata export column {column!r}")
            columns.add(column)
    return captures
