"""Plain text shown after a human survey response is submitted."""

from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field


def nonblank_text(value: str) -> str:
    if not value.strip():
        raise ValueError("Completion text must contain visible text.")
    return value


CompletionText = Annotated[str, AfterValidator(nonblank_text)]


class CompletionMessages(BaseModel):
    model_config = ConfigDict(extra="forbid")

    default_text: CompletionText | None = None
    by_question: dict[str, CompletionText | None] = Field(default_factory=dict)
