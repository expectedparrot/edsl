"""Serializable structured-response contracts for workflow steps."""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any, Mapping, Sequence

from edsl import QuestionBudget, QuestionMatrix, Survey


def validate_text_requirements(survey, answers, optional_text_questions=()):
    """Apply the workflow's serialized text policy before accepting an answer.

    Free-text fields are required unless named in optional_text_questions, just
    as in the browser. Do not strip whitespace or rewrite participant messages.
    Question type/shape validation remains the delivery adapter's responsibility.
    """
    optional = set(optional_text_questions)
    for question in survey.questions:
        if (
            question.question_type == "free_text"
            and question.question_name not in optional
            and answers.get(question.question_name) == ""
        ):
            raise ValueError(
                f"{question.question_name}: enter text or declare the field optional."
            )


@dataclass(frozen=True)
class AnswerKey:
    """Data-only practice checks, enforced before any answer/effect intent."""

    answers: Mapping[str, Any]
    feedback: Mapping[str, str]

    def __post_init__(self):
        from edsl._data_contracts import validate_data

        validate_data(dict(self.answers), path="answer key")
        if not self.answers or any(
            not isinstance(k, str) or not k or type(v) not in (str, int, float, bool)
            for k, v in self.answers.items()
        ):
            raise ValueError("Answer keys require named scalar answers")
        if set(self.feedback) - set(self.answers) or any(
            not isinstance(v, str) or not v.strip() for v in self.feedback.values()
        ):
            raise ValueError("Answer-key feedback must name checked answers")

    def to_dict(self):
        return {
            "type": "answer_key",
            "answers": dict(self.answers),
            "feedback": dict(self.feedback),
        }

    @classmethod
    def from_dict(cls, data):
        if set(data) - {"type", "answers", "feedback"}:
            raise ValueError("Unknown answer-key field")
        if not isinstance(data.get("answers"), Mapping) or not isinstance(
            data.get("feedback", {}), Mapping
        ):
            raise ValueError("Answer-key answers and feedback must be mappings")
        return cls(dict(data["answers"]), dict(data.get("feedback", {})))

    def validate_survey(self, survey):
        questions = {q.question_name: q for q in survey.questions}
        for name, expected in self.answers.items():
            if name not in questions:
                raise ValueError(f"Answer key names unknown question {name!r}")
            questions[name].response_model.model_validate({"answer": expected})

    def validate(self, answers):
        for name, expected in self.answers.items():
            actual = answers.get(name)
            if actual != expected or isinstance(actual, bool) != isinstance(
                expected, bool
            ):
                raise ValueError(
                    self.feedback.get(name, f"Try {name} again before continuing.")
                )


def validate_choice_mapping(rows, options, response):
    """Validate literal matrix values without dropping rows or coercing booleans."""
    if not isinstance(response, Mapping) or set(response) != set(rows):
        raise ValueError(f"choice table requires exactly rows {list(rows)!r}")
    if any(
        isinstance(value, bool) or value not in options for value in response.values()
    ):
        raise ValueError("choice table contains an invalid option")


def normalize_allocation(targets, response):
    """Unify browser mappings and EDSL raw/translated budget answers."""
    if isinstance(response, list):
        if all(isinstance(item, Mapping) for item in response):
            pairs = [pair for item in response for pair in item.items()]
            if any(len(item) != 1 for item in response) or len(
                {k for k, _ in pairs}
            ) != len(pairs):
                raise ValueError("Allocation targets must occur exactly once")
            response = dict(pairs)
        elif len(response) == len(targets):
            response = dict(zip(targets, response))
    if not isinstance(response, Mapping) or set(response) != set(targets):
        raise ValueError(f"Allocation requires exactly targets {list(targets)!r}")
    if any(
        type(value) not in (int, float) or not math.isfinite(value) or value < 0
        for value in response.values()
    ):
        raise ValueError("Allocation requires finite nonnegative numeric values")
    return {target: response[target] for target in targets}


@dataclass(frozen=True)
class ChoiceTable:
    question_name: str
    question_text: str
    rows: tuple[str, ...]
    options: tuple[Any, ...]
    require_monotone: bool = False

    def __init__(
        self,
        question_name: str,
        question_text: str,
        rows: Sequence[str],
        options: Sequence[Any],
        *,
        require_monotone: bool = False,
    ):
        object.__setattr__(self, "question_name", question_name)
        object.__setattr__(self, "question_text", question_text)
        object.__setattr__(self, "rows", tuple(rows))
        object.__setattr__(self, "options", tuple(options))
        object.__setattr__(self, "require_monotone", require_monotone)
        if not question_name or not self.rows or not self.options:
            raise ValueError("choice table requires a name, rows, and options")
        if type(require_monotone) is not bool:
            raise ValueError("choice-table require_monotone must be boolean")
        if len(set(self.rows)) != len(self.rows) or len(set(self.options)) != len(
            self.options
        ):
            raise ValueError("choice-table rows and options must be unique")

    def survey(self) -> Survey:
        return Survey(
            [
                QuestionMatrix(
                    question_name=self.question_name,
                    question_text=self.question_text,
                    question_items=list(self.rows),
                    question_options=list(self.options),
                    include_comment=False,
                )
            ]
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": "choice_table",
            "question_name": self.question_name,
            "question_text": self.question_text,
            "rows": list(self.rows),
            "options": list(self.options),
            "require_monotone": self.require_monotone,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "ChoiceTable":
        return cls(
            data["question_name"],
            data["question_text"],
            data["rows"],
            data["options"],
            require_monotone=data.get("require_monotone", False),
        )

    def validate(self, answers: Mapping[str, Any]) -> None:
        response = answers.get(self.question_name)
        validate_choice_mapping(self.rows, self.options, response)
        if self.require_monotone:
            indices = [self.options.index(response[row]) for row in self.rows]
            if indices != sorted(indices):
                raise ValueError(
                    f"choice table {self.question_name!r} violates monotone option order"
                )


@dataclass(frozen=True, init=False)
class StrategyTable(ChoiceTable):
    def to_dict(self) -> dict[str, Any]:
        return {**super().to_dict(), "type": "strategy_table"}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "StrategyTable":
        return cls(
            data["question_name"],
            data["question_text"],
            data["rows"],
            data["options"],
            require_monotone=data.get("require_monotone", False),
        )


@dataclass(frozen=True)
class AllocationVector:
    question_name: str
    question_text: str
    targets: tuple[str, ...]
    budget: int
    exact: bool = True
    whole_numbers: bool = False

    def __init__(
        self,
        question_name: str,
        question_text: str,
        targets: Sequence[str],
        budget: int,
        *,
        exact: bool = True,
        whole_numbers: bool = False,
    ):
        object.__setattr__(self, "question_name", question_name)
        object.__setattr__(self, "question_text", question_text)
        object.__setattr__(self, "targets", tuple(targets))
        object.__setattr__(self, "budget", budget)
        object.__setattr__(self, "exact", exact)
        object.__setattr__(self, "whole_numbers", whole_numbers)
        if (
            not question_name
            or not self.targets
            or len(set(self.targets)) != len(self.targets)
        ):
            raise ValueError("allocation vector requires a name and unique targets")
        if type(budget) is not int or budget < 0:
            raise ValueError("allocation-vector budget must be a nonnegative integer")
        if type(exact) is not bool:
            raise ValueError("allocation-vector exact must be boolean")
        if type(whole_numbers) is not bool:
            raise ValueError("allocation-vector whole_numbers must be boolean")

    def survey(self) -> Survey:
        return Survey(
            [
                QuestionBudget(
                    question_name=self.question_name,
                    question_text=self.question_text
                    + (
                        " Use whole numbers for every allocation."
                        if self.whole_numbers
                        else ""
                    ),
                    question_options=list(self.targets),
                    budget_sum=self.budget,
                    permissive=not self.exact,
                    include_comment=False,
                )
            ]
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": "allocation_vector",
            "question_name": self.question_name,
            "question_text": self.question_text,
            "targets": list(self.targets),
            "budget": self.budget,
            "exact": self.exact,
            **({"whole_numbers": True} if self.whole_numbers else {}),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "AllocationVector":
        return cls(
            data["question_name"],
            data["question_text"],
            data["targets"],
            data["budget"],
            exact=data.get("exact", True),
            whole_numbers=data.get("whole_numbers", False),
        )

    def normalize(self, answers):
        response = normalize_allocation(self.targets, answers.get(self.question_name))
        if self.whole_numbers:
            if any(
                isinstance(value, float) and not value.is_integer()
                for value in response.values()
            ):
                raise ValueError(
                    f"allocation vector {self.question_name!r} requires whole numbers"
                )
            # Budget answer validation returns floats even for integer inputs.
            # Canonicalize exactly integral values before preparing state effects.
            response = {target: int(value) for target, value in response.items()}
        return {
            **answers,
            self.question_name: response,
        }

    def validate(self, answers: Mapping[str, Any]) -> None:
        response = self.normalize(answers)[self.question_name]
        values = list(response.values())
        if any(not isinstance(value, (int, float)) or value < 0 for value in values):
            raise ValueError(
                f"allocation vector {self.question_name!r} requires nonnegative numeric values"
            )
        total = sum(values)
        if (self.exact and total != self.budget) or (
            not self.exact and total > self.budget
        ):
            relation = "equal" if self.exact else "not exceed"
            raise ValueError(
                f"allocation vector {self.question_name!r} total must {relation} {self.budget}"
            )


def structured_contract_from_dict(
    data: Mapping[str, Any]
) -> ChoiceTable | StrategyTable | AllocationVector | AnswerKey:
    classes = {
        "choice_table": ChoiceTable,
        "strategy_table": StrategyTable,
        "allocation_vector": AllocationVector,
        "answer_key": AnswerKey,
    }
    try:
        return classes[data["type"]].from_dict(data)
    except KeyError as exc:
        raise ValueError(
            f"unsupported structured response contract {data.get('type')!r}"
        ) from exc
