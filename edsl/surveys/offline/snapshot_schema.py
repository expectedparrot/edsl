"""The shape of an offline survey snapshot, checked when one is made or received.

This checks structure only. Whether the plan matches the authored survey is checked by
compiling it (see validate_snapshot).
"""

from typing import Annotated, Literal, Optional, Union

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    ValidationError,
    field_validator,
    model_validator,
)

Scalar = Union[str, int, float]
NonBlank = Annotated[str, Field(pattern=r"\S")]


class SnapshotPart(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class AlwaysCondition(SnapshotPart):
    always: bool


class AnswerCondition(SnapshotPart):
    key: str
    op: Literal["==", "!=", "<", "<=", ">", ">=", "in", "not in"]
    value: Union[Scalar, list[Scalar]]


class PlanRule(SnapshotPart):
    condition: Union[AlwaysCondition, AnswerCondition]
    # None ends the interview.
    target: Optional[str]


class PlanQuestion(SnapshotPart):
    # Each question type adds its own settings.
    model_config = ConfigDict(extra="allow")

    question_name: str
    question_text: str
    question_type: str
    question_options: Optional[list[Scalar]] = None
    instructions: list[str]
    before: list[PlanRule]
    after: list[PlanRule]
    draft_schema: dict[str, JsonValue]
    answer_schema: dict[str, JsonValue]


class Plan(SnapshotPart):
    names: Annotated[list[str], Field(min_length=1)]
    questions: dict[str, PlanQuestion]
    blocks: list[list[str]]
    shuffle: list[str]

    @model_validator(mode="after")
    def names_agree(self):
        names = set(self.names)
        if len(names) != len(self.names):
            raise ValueError("A question name is repeated.")
        if names != set(self.questions) or any(
            q.question_name != name for name, q in self.questions.items()
        ):
            raise ValueError("The question names and definitions differ.")
        used = {*self.shuffle, *(name for block in self.blocks for name in block)}
        for question in self.questions.values():
            for rule in [*question.before, *question.after]:
                if rule.target is not None:
                    used.add(rule.target)
                if isinstance(rule.condition, AnswerCondition):
                    used.add(rule.condition.key)
        if used - names:
            raise ValueError(f"Unknown questions: {', '.join(sorted(used - names))}.")
        return self


class OfflineSnapshot(SnapshotPart):
    format: Literal["edsl.offline-survey"]
    runtime_version: Literal[1]
    survey_id: NonBlank
    survey_version: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    title: NonBlank
    # EDSL's own serialization, which Survey.from_dict checks.
    definition: dict[str, JsonValue]
    plan: Plan

    @field_validator("runtime_version", mode="before")
    @classmethod
    def integer_version(cls, value):
        # True == 1, so Literal alone would accept it.
        if type(value) is not int:
            raise ValueError("Expected an integer runtime version.")
        return value


def check_snapshot(spec):
    """Raise ValueError if spec isn't a well-formed snapshot.

    Returns nothing: keep using spec itself, whose exact contents survey_version hashes.
    """
    try:
        OfflineSnapshot.model_validate(spec)
    except ValidationError as exc:
        issues = [
            f"{'.'.join(map(str, item['loc'])) or 'snapshot'}: {item['msg']}"
            for item in exc.errors(include_input=False, include_url=False)
        ]
        raise ValueError("Invalid offline snapshot. " + "; ".join(issues)) from exc
