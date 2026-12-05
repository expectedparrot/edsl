"""Per-choice inputs for a rank question, keyed by the authored option label."""

import math
from typing import Literal, Optional

from pydantic import (
    BaseModel,
    ConfigDict,
    FiniteFloat,
    StrictFloat,
    StrictInt,
    model_validator,
)

from .exceptions import QuestionCreationValidationError


class RankChoiceField(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["text", "number", "integer"]
    required: bool = False
    minimum: Optional[FiniteFloat] = None
    maximum: Optional[FiniteFloat] = None

    @model_validator(mode="after")
    def check_bounds(self):
        if self.type == "text" and (
            self.minimum is not None or self.maximum is not None
        ):
            raise ValueError("Text fields cannot set numeric bounds")
        if (
            self.minimum is not None
            and self.maximum is not None
            and self.minimum > self.maximum
        ):
            raise ValueError("minimum exceeds maximum")
        if (
            self.type == "integer"
            and self.minimum is not None
            and self.maximum is not None
            and math.ceil(self.minimum) > math.floor(self.maximum)
        ):
            raise ValueError("Bounds must contain a whole number")
        return self

    def example_value(self):
        if self.type == "text":
            return "Example"
        if self.minimum is not None and self.minimum > 0:
            return math.ceil(self.minimum) if self.type == "integer" else self.minimum
        if self.maximum is not None and self.maximum < 0:
            return math.floor(self.maximum) if self.type == "integer" else self.maximum
        return 0

    def check_value(self, value):
        if self.type == "text":
            if not isinstance(value, str) or not value.strip():
                raise ValueError("Expected nonblank text")
            return
        if type(value) not in (int, float) or (
            isinstance(value, float) and not math.isfinite(value)
        ):
            raise ValueError("Expected a finite number")
        if self.type == "integer" and type(value) is not int:
            raise ValueError("Expected a whole number")
        if self.minimum is not None and value < self.minimum:
            raise ValueError(f"Value is below {self.minimum}")
        if self.maximum is not None and value > self.maximum:
            raise ValueError(f"Value exceeds {self.maximum}")


def normalize_fields(options, fields):
    try:
        if (
            not isinstance(fields, dict)
            or not isinstance(options, list)
            or set(fields) - set(options)
        ):
            raise ValueError("choice_fields must be keyed by existing option labels")
        return {
            name: RankChoiceField.model_validate(spec).model_dump(exclude_defaults=True)
            for name, spec in fields.items()
        }
    except (TypeError, ValueError) as exc:
        raise QuestionCreationValidationError(str(exc)) from exc


def rank_with_values_response(rank_model, options, fields, use_code):
    specs = {k: RankChoiceField.model_validate(v) for k, v in fields.items()}

    class RankedValues(BaseModel):
        model_config = ConfigDict(extra="forbid")
        ranking: list[StrictInt | str]
        choice_values: dict[str, str | StrictInt | StrictFloat]

        @model_validator(mode="after")
        def validate_values(self):
            rank_model(answer=self.ranking)
            labels = [options[i] for i in self.ranking] if use_code else self.ranking
            for name, value in self.choice_values.items():
                if name not in specs or name not in labels:
                    raise ValueError(f"No field on ranked choice {name!r}")
                try:
                    specs[name].check_value(value)
                except ValueError as exc:
                    raise ValueError(f"{name}: {exc}") from exc
            for name in labels:
                if (
                    name in specs
                    and specs[name].required
                    and name not in self.choice_values
                ):
                    raise ValueError(f"Missing value for ranked choice {name!r}")
            return self

    from .question_rank import RankResponseBase

    class RankWithValuesResponse(RankResponseBase):
        model_config = ConfigDict(extra="forbid")
        answer: RankedValues

    return RankWithValuesResponse
