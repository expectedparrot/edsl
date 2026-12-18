"""Admission to a human survey based on an existing EDSL completion counter."""

from pydantic import BaseModel, ConfigDict, Field

from .completion_messages import CompletionText


class EntryQuota(BaseModel):
    """Read the survey's first quota check once, before opening a new session."""

    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=1)
    closed_text: CompletionText | None = None

    # In arm order. Omit for the original single-counter admission check.
    all_of: list[str] | None = Field(default=None, min_length=2)

    def read_step(self, survey):
        """Return the read for a single-counter policy."""
        step, = self.read_steps(survey)
        return step

    def read_steps(self, survey):
        from ..questions import QuestionCompute

        name = self.question
        reads = survey._state_reads.get(name, ())
        if (
            not survey.questions
            or survey.question_names[0] != name
            or not isinstance(survey.questions[0], QuestionCompute)
            or len(reads) != (len(self.all_of) if self.all_of else 1)
            or survey._state_before_writes.get(name)
            or survey._state_writes.get(name)
        ):
            raise ValueError(
                "The entry quota must reference a read-only first compute question."
            )
        if self.all_of:
            from ..sharedstate.completion_quota import quota_pool_template

            gate = survey.questions[0]
            if (
                [step.target for step in reads] != self.all_of
                or gate.result_type != "json"
                or gate.question_text != quota_pool_template(self.all_of)
            ):
                raise ValueError("The admission pool must match the ordered quota reads.")
        for step in reads:
            self._validate_counter(step)
        return tuple(reads)

    @staticmethod
    def _validate_counter(step):
        from ..sharedstate import completion_quota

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
