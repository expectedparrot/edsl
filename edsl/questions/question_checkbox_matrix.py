"""Checkbox matrix question type."""

from __future__ import annotations

import random
from html import escape
from typing import Any, Dict, List, Optional, Type, Union

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .decorators import inject_exception
from .descriptors import (
    BaseDescriptor,
    OptionLabelDescriptor,
    QuestionOptionsDescriptor,
    QuestionTextDescriptor,
)
from .exceptions import QuestionCreationValidationError
from . import markdown_layout as md
from .question_base import QuestionBase
from .option_content import OptionContentMixin, _checked_option_content
from .response_validator_abc import ResponseValidatorABC


class CheckboxMatrixResponseValidator(ResponseValidatorABC):
    """Validate model responses without silently changing their selections."""

    required_params = ["question_items", "question_options", "permissive"]
    valid_examples = [
        (
            {"answer": {"Monday": ["Exercise"]}},
            {
                "question_items": ["Monday"],
                "question_options": ["Exercise"],
                "permissive": False,
            },
        )
    ]
    invalid_examples = [
        (
            {"answer": {"Monday": ["Unknown"]}},
            {
                "question_items": ["Monday"],
                "question_options": ["Exercise"],
                "permissive": False,
            },
            "Invalid option",
        )
    ]

    def fix(self, response, verbose=False):
        return response


class MatrixItemsDescriptor(BaseDescriptor):
    """Validate row labels without applying option-selection constraints."""

    def validate(self, value, instance):
        if not isinstance(value, list) or len(value) < 1:
            raise QuestionCreationValidationError("question_items must be a non-empty list.")
        if not all(isinstance(item, str) and item for item in value):
            raise QuestionCreationValidationError("question_items must contain non-empty strings.")
        if len(value) != len(set(value)):
            raise QuestionCreationValidationError("question_items must be unique.")


def create_checkbox_matrix_response(
    question_items: List[str],
    question_options: List[Union[int, str, float]],
    min_selections: int,
    max_selections: int,
    permissive: bool = False,
    exclusive_options: Optional[List[str]] = None,
    column_limits: Optional[Dict[str, int]] = None,
    exact_selections: Optional[Dict[str, List[str]]] = None,
) -> Type[BaseModel]:
    """Build a response model with per-row checkbox validation."""

    class CheckboxMatrixResponse(BaseModel):
        answer: Dict[str, List[Any]] = Field(description="Selected options for each row")
        comment: Optional[str] = None
        generated_tokens: Optional[Any] = None

        model_config = ConfigDict(extra="allow" if permissive else "forbid")

        @model_validator(mode="after")
        def validate_rows(self):
            answer = self.answer
            missing = [row for row in question_items if row not in answer]
            extra = [row for row in answer if row not in question_items]
            if not permissive and missing:
                raise ValueError(f"Missing responses for rows: {missing}")
            if not permissive and extra:
                raise ValueError(f"Unexpected rows: {extra}")

            for row, selected in answer.items():
                if permissive:
                    continue
                invalid = [
                    value
                    for value in selected
                    if not any(
                        type(value) is type(option) and value == option
                        for option in question_options
                    )
                ]
                if invalid:
                    raise ValueError(f"Invalid options for row {row!r}: {invalid}")
                if len(selected) != len(set((type(value).__name__, repr(value)) for value in selected)):
                    raise ValueError(f"Duplicate selections for row {row!r}")
                if exclusive_options and any(value in exclusive_options for value in selected):
                    if len(selected) != 1:
                        raise ValueError(f"Exclusive options must be selected alone in row {row!r}")
                    continue
                if not min_selections <= len(selected) <= max_selections:
                    raise ValueError(
                        f"Row {row!r} must have between {min_selections} and {max_selections} selections; got {len(selected)}"
                    )
            if not permissive:
                if exact_selections and any(
                    set(answer[row]) != set(keys) for row, keys in exact_selections.items()
                ):
                    raise ValueError("Please check your selections and try again.")
                for column, limit in (column_limits or {}).items():
                    if sum(column in selected for selected in answer.values()) > limit:
                        raise ValueError(f"Select {column!r} in at most {limit} {'row' if limit == 1 else 'rows'}.")
            return self

    return CheckboxMatrixResponse


def limited_matrix_example(items, options, exclusive, minimum, maximum, limits):
    """Fill one row at a time while reserving capacity for the remaining rows."""
    remaining = {option: limits.get(option, len(items)) for option in options}
    result = {}
    for item in items:
        available = [k for k in options if remaining[k] > 0]
        # An exclusive selection satisfies even a higher minimum by itself.
        alone = next((k for k in available if k in exclusive), None)
        if alone is not None and maximum:
            selected = [alone]
        else:
            regular = sorted(available, key=remaining.get, reverse=True)
            if len(regular) < minimum:
                raise QuestionCreationValidationError("Column limits cannot satisfy all row minimums.")
            selected = regular[:min(maximum, max(1, minimum))]
        for key in selected:
            remaining[key] -= 1
        result[item] = selected
    return result


def resolve_column_bank(data):
    """Restrict labels, exclusivity and selection limits to the served axis."""
    keys = data.get("question_options")
    labels = data.get("column_labels")
    if not labels or not isinstance(keys, list):
        return
    if not keys or any(key not in labels for key in keys):
        raise QuestionCreationValidationError("Expected nonempty, labeled checkbox matrix columns.")
    data["column_labels"] = {key: labels[key] for key in keys}
    if data.get("exclusive_options"):
        data["exclusive_options"] = [key for key in data["exclusive_options"] if key in keys]
    if data.get("max_selections") is not None:
        data["max_selections"] = min(data["max_selections"], len(keys))


class QuestionCheckboxMatrix(OptionContentMixin, QuestionBase):
    """A checkbox grid with fixed row labels and multiple selections per row.

    Answers are dictionaries mapping each row label to a list of selected option
    values, for example ``{"Monday": ["Exercise", "Cooking"]}``.
    """

    question_type = "checkbox_matrix"
    question_text = QuestionTextDescriptor()
    question_items = MatrixItemsDescriptor()
    question_options = QuestionOptionsDescriptor()
    option_labels = OptionLabelDescriptor()
    response_validator_class = CheckboxMatrixResponseValidator
    _response_model = None

    @property
    def min_selections(self):
        return self.__dict__.get("_min_selections", 0)

    @min_selections.setter
    def min_selections(self, value):
        self.__dict__["_min_selections"] = value

    @property
    def max_selections(self):
        return self.__dict__.get("_max_selections", len(self.question_options))

    @max_selections.setter
    def max_selections(self, value):
        self.__dict__["_max_selections"] = value

    @property
    def permissive(self):
        return self.__dict__.get("_permissive", False)

    @permissive.setter
    def permissive(self, value):
        self.__dict__["_permissive"] = value

    def __init__(
        self,
        question_name: str,
        question_text: str,
        question_items: List[str],
        question_options: Union[List[Union[int, str, float]], str],
        option_labels: Optional[Dict[Union[int, str, float], str]] = None,
        min_selections: Optional[int] = None,
        max_selections: Optional[int] = None,
        include_comment: bool = True,
        answering_instructions: Optional[str] = None,
        question_presentation: Optional[str] = None,
        permissive: bool = False,
        randomize_items: bool = False,
        items_to_pin: Optional[List[str]] = None,
        exclusive_options: Optional[List[str]] = None,
        column_labels: Optional[Dict[str, str]] = None,
        item_labels: Optional[Dict[str, str]] = None,
        cell_content: Optional[dict] = None,
        column_limits: Optional[Dict[str, int]] = None,
        exact_selections: Optional[Dict[str, List[str]]] = None,
    ):
        self.question_name = question_name
        self.question_text = question_text
        if column_labels is not None:
            if (
                not isinstance(column_labels, dict) or not column_labels or option_labels
                or any(not isinstance(k, str) or not k or not isinstance(v, str)
                       for k, v in column_labels.items())
                or (isinstance(question_options, list) and set(question_options) != set(column_labels))
            ):
                raise QuestionCreationValidationError(
                    "column_labels must supply one string per text key without option_labels."
                )
            self._column_labels = dict(column_labels)
        bank = list(column_labels) if column_labels else question_options
        self.min_selections = 0 if min_selections is None else min_selections
        self.max_selections = (
            len(bank) if max_selections is None else max_selections
        )
        if self.min_selections < 0 or self.max_selections < self.min_selections:
            raise QuestionCreationValidationError(
                "Selection bounds must be non-negative and max_selections must be "
                "at least min_selections."
            )
        if self.max_selections > len(bank):
            raise QuestionCreationValidationError(
                "max_selections cannot exceed the number of question_options."
            )
        self.question_items = question_items
        self.question_options = question_options
        if item_labels is not None:
            if (not isinstance(item_labels, dict) or item_labels.keys() != set(question_items)
                    or not all(isinstance(label, str) for label in item_labels.values())):
                raise QuestionCreationValidationError("Supply one string label per matrix row.")
            self._item_labels = dict(item_labels)
        if cell_content is not None:
            if (not isinstance(cell_content, dict) or cell_content.keys() != set(question_items)
                    or any(mark in row for row in question_items for mark in ("{{", "{%", "{#"))
                    or not isinstance(question_options, list)
                    or any(not isinstance(row, dict) or row.keys() != set(question_options)
                           for row in cell_content.values())):
                raise QuestionCreationValidationError("Supply every cell of a static checkbox matrix.")
            self._cell_content = {
                item: _checked_option_content(question_options, row, allow_numbers=False)
                for item, row in cell_content.items()
            }

        if exclusive_options is not None and (
            not isinstance(exclusive_options, list)
            or not isinstance(bank, list)
            or any(not isinstance(value, str) or value not in bank for value in exclusive_options)
            or len(set(exclusive_options)) != len(exclusive_options)
            or (exclusive_options and self.max_selections == 0)
        ):
            raise QuestionCreationValidationError(
                "exclusive_options must be unique text options that can be selected."
            )
        if exclusive_options:
            self._exclusive_options = list(exclusive_options)
        if column_limits is not None:
            if (not isinstance(column_limits, dict) or not isinstance(question_options, list)
                    or any(not isinstance(k, str) or not k or "{{" in k or "{%" in k for k in question_options)
                    or any(k not in question_options or type(n) is not int or not 0 <= n <= len(question_items)
                           for k, n in column_limits.items())):
                raise QuestionCreationValidationError(
                    "column_limits must map fixed text columns to integer counts from zero to the number of rows."
                )
            if column_limits:
                limited_matrix_example(question_items, question_options, self.exclusive_options,
                                       self.min_selections, self.max_selections, column_limits)
                self._column_limits = dict(column_limits)
        if exact_selections is not None:
            if (permissive or not isinstance(question_options, list)
                    or not isinstance(exact_selections, dict)
                    or set(exact_selections) != set(question_items)
                    or any(not isinstance(keys, list) for keys in exact_selections.values())
                    or not any(exact_selections.values())
                    or any(not isinstance(k, str) or any(m in k for m in ("{{", "{%", "{#"))
                           for k in question_items + question_options)):
                raise QuestionCreationValidationError(
                    "exact_selections requires fixed text keys, a list per row, at least one selection and strict validation."
                )
            try:
                create_checkbox_matrix_response(
                    question_items, question_options, self.min_selections, self.max_selections,
                    exclusive_options=self.exclusive_options, column_limits=self.column_limits,
                )(answer=exact_selections)
            except ValueError as exc:
                raise QuestionCreationValidationError(
                    "exact_selections must be a valid checkbox matrix answer."
                ) from exc
            self._exact_selections = {row: list(keys) for row, keys in exact_selections.items()}
        self.option_labels = option_labels or {}
        self.include_comment = include_comment
        self.answering_instructions = answering_instructions
        self.question_presentation = question_presentation
        self.permissive = permissive
        if not isinstance(randomize_items, bool):
            raise QuestionCreationValidationError("randomize_items must be a boolean")
        if randomize_items:
            self._randomize_items = True
        if items_to_pin is not None:
            if (
                not isinstance(items_to_pin, list)
                or any(item not in question_items for item in items_to_pin)
                or len(set(items_to_pin)) != len(items_to_pin)
            ):
                raise QuestionCreationValidationError("Pin each matrix row by its unique label")
            if items_to_pin:
                self._items_to_pin = list(items_to_pin)

    @property
    def randomize_items(self) -> bool:
        """Shuffle row positions while keeping answers keyed by row label."""
        return getattr(self, "_randomize_items", False)

    @property
    def items_to_pin(self) -> List[str]:
        """Labels that stay at their authored positions."""
        return getattr(self, "_items_to_pin", [])

    @property
    def cell_content(self):
        """Literal text and scenario pictures keyed by row, then column."""
        return getattr(self, "_cell_content", None)

    @property
    def item_labels(self):
        return getattr(self, "_item_labels", None)

    def option_image_fields(self, options=None):
        if self.cell_content:
            for item in self.question_items:
                for option in self.question_options if options is None else options:
                    for part in self.cell_content[item][option]:
                        if isinstance(part, dict):
                            yield part["field"]

    @property
    def column_labels(self) -> Optional[Dict[str, str]]:
        """Display text by stable column key, including duplicate or piped labels."""
        return getattr(self, "_column_labels", None)

    @property
    def exclusive_options(self) -> list[str]:
        """Columns that must be checked alone within their row."""
        return list(getattr(self, "_exclusive_options", []))

    @property
    def column_limits(self) -> dict[str, int]:
        """Maximum number of rows that can select each named column."""
        return dict(getattr(self, "_column_limits", {}))

    @property
    def exact_selections(self) -> Optional[Dict[str, List[str]]]:
        """Required set of column keys per row for a practice or attention check."""
        if hasattr(self, "_exact_selections"):
            return {row: list(keys) for row, keys in self._exact_selections.items()}
        return None

    def create_response_model(self) -> Type[BaseModel]:
        return create_checkbox_matrix_response(
            self.question_items,
            self.question_options,
            self.min_selections,
            self.max_selections,
            self.permissive,
            self.exclusive_options,
            self.column_limits,
            self.exact_selections,
        )

    def _simulate_answer(self) -> dict:
        if self.exact_selections:
            return {"answer": self.exact_selections, "comment": "Sample checkbox matrix response"}
        if self.column_limits:
            answer = limited_matrix_example(
                self.question_items, self.question_options, self.exclusive_options,
                self.min_selections, self.max_selections, self.column_limits,
            )
            return {"answer": answer, "comment": "Sample checkbox matrix response"}
        answer = {}
        exclusive = self.exclusive_options
        regular = [value for value in self.question_options if value not in exclusive]
        maximum = min(self.max_selections, len(regular))
        for row in self.question_items:
            if exclusive and (maximum < self.min_selections or random.choice([True, False])):
                answer[row] = [random.choice(exclusive)]
            else:
                count = random.randint(self.min_selections, maximum)
                answer[row] = random.sample(regular, count)
        return {"answer": answer, "comment": "Sample checkbox matrix response"}

    def _markdown_answer(self, view):
        return md.matrix(
            self,
            "For each row: "
            + md.select_count(self.min_selections, self.max_selections)
            + (". Choose any of these alone in its row: " + ", ".join(self.exclusive_options)
               if self.exclusive_options else "")
            + "".join(f". Select {k} in at most {v} {'row' if v == 1 else 'rows'}" for k, v in self.column_limits.items()),
            marker="☐",
        )

    @property
    def question_html_content(self) -> str:
        from jinja2 import Template

        return Template(
            """
            <table class="checkbox-matrix-question">
              <thead><tr><th></th>
                {% for option in question_options %}
                <th>{{ option_labels.get(option, option) }}</th>
                {% endfor %}
              </tr></thead>
              <tbody>
                {% for item in question_items %}
                <tr><th>{{ item_labels.get(item, item) }}</th>
                  {% for option in question_options %}
                  <td>{% if cells %}{{ cells[item][option] }} {% endif %}<input type="checkbox" name="{{ question_name }}_{{ item }}"
                             value="{{ option }}"></td>
                  {% endfor %}
                </tr>
                {% endfor %}
              </tbody>
            </table>
            """
        ).render(
            question_name=escape(self.question_name, quote=True),
            item_labels={escape(k): escape(v) for k, v in (self.item_labels or {}).items()},
            cells={
                escape(item): {
                    column: escape("".join(
                        part if isinstance(part, str) else part.get("alt") or f"[{part['field']}]"
                        for part in parts
                    ))
                    for column, parts in row.items()
                }
                for item, row in (self.cell_content or {}).items()
            },
            question_items=[escape(item, quote=True) for item in self.question_items],
            question_options=[escape(str(option), quote=True) for option in self.question_options],
            option_labels={
                key: escape(str(label), quote=True)
                for key, label in (self.column_labels or self.option_labels).items()
            },
        )

    @classmethod
    @inject_exception
    def example(cls) -> "QuestionCheckboxMatrix":
        return cls(
            question_name="weekly_activities",
            question_text="Which activities do you do on each day?",
            question_items=["Monday", "Tuesday", "Wednesday"],
            question_options=["Exercise", "Cooking", "Reading"],
            min_selections=0,
            max_selections=2,
        )
