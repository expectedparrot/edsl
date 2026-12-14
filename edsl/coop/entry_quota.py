"""Admission to a human survey based on an existing EDSL completion counter."""

from pydantic import BaseModel, ConfigDict, Field

from .completion_messages import CompletionText


class EntryQuota(BaseModel):
    """Read the survey's first quota check once, before opening a new session."""

    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=1)
    closed_text: CompletionText | None = None

    def read_step(self, survey):
        from ..questions import QuestionCompute
        from ..sharedstate import completion_quota

        name = self.question
        reads = survey._state_reads.get(name, ())
        if (
            not survey.questions
            or survey.question_names[0] != name
            or not isinstance(survey.questions[0], QuestionCompute)
            or len(reads) != 1
            or survey._state_before_writes.get(name)
            or survey._state_writes.get(name)
        ):
            raise ValueError(
                "The entry quota must reference a read-only first compute question."
            )
        step = reads[0]
        machine = step.definition.machines.get(step.target)
        limit = machine.constants.get("limit") if machine is not None else None
        if (
            not isinstance(step.scope, str)
            or not step.scope.strip()
            or type(limit) is not int
            or limit < 0
            or completion_quota(limit).to_dict() != machine.to_dict()
        ):
            raise ValueError(
                "The entry quota needs a completion counter with a fixed study scope."
            )
        return step
