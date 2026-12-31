"""A shared set of rows with an independently typed response in each column."""

from __future__ import annotations

import json
import math
import re
from typing import Any, Literal

from jinja2 import Environment
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from . import markdown_layout as md
from .decorators import inject_exception
from .descriptors import QuestionTextDescriptor
from .exceptions import QuestionCreationValidationError
from .question_base import QuestionBase
from .question_checkbox_matrix import MatrixItemsDescriptor
from .response_validator_abc import ResponseValidatorABC


class TableField(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    key: str = Field(min_length=1)
    label: str


class TableColumn(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    key: str = Field(min_length=1)
    label: str
    kind: Literal["radio", "dropdown", "checkbox", "text", "number"]
    required: bool = False
    options: list[str] = Field(default_factory=list)
    fields: list[TableField] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_domain(self):
        if self.kind in ("text", "number"):
            if (
                self.options
                or not self.fields
                or len({f.key for f in self.fields}) != len(self.fields)
            ):
                raise ValueError("Entry columns need named input fields")
        elif (
            self.fields
            or not self.options
            or "" in self.options
            or len(set(self.options)) != len(self.options)
        ):
            raise ValueError("Choice columns need distinct, nonempty options")
        return self

    def validate_cell(self, value):
        if self.kind in ("radio", "dropdown"):
            return isinstance(value, str) and value in self.options
        if self.kind == "checkbox":
            return (
                isinstance(value, list)
                and (bool(value) or not self.required)
                and all(isinstance(v, str) and v in self.options for v in value)
                and len(set(value)) == len(value)
            )
        field_keys = {f.key for f in self.fields}
        if not isinstance(value, dict) or value.keys() - field_keys:
            return False
        if self.required and value.keys() != field_keys:
            return False
        if self.kind == "text":
            return all(
                isinstance(v, str) and (bool(v.strip()) or not self.required)
                for v in value.values()
            )
        return all(
            type(v) is int or (type(v) is float and math.isfinite(v))
            for v in value.values()
        )


_CLOSING_FENCE = re.compile(r"^```")
_COMMENT_LABEL = re.compile(r"^COMMENT:\s*", re.I)


class SideBySideResponseValidator(ResponseValidatorABC):
    required_params = []
    valid_examples = []
    invalid_examples = []

    def fix(self, response, verbose=False):
        r"""Read the whole answer object back from the model's reply.

        Without a ``COMMENT:`` line, the reply is split at its first newline, so an
        object written over several lines arrives as ``{`` with the rest taken as the
        comment. The first object in the reply is the answer, and any text after it
        the comment.

        >>> v = SideBySideResponseValidator(response_model=None)
        >>> v.fix({"answer": "{", "generated_tokens": '{\n  "A": {}\n}\nFine.'})
        {'answer': {'A': {}}, 'generated_tokens': '{\n  "A": {}\n}\nFine.', 'comment': 'Fine.'}
        """
        tokens = (
            response.get("generated_tokens") if isinstance(response, dict) else None
        )
        start = tokens.find("{") if isinstance(tokens, str) else -1
        if start == -1:
            return response
        try:
            answer, end = json.JSONDecoder().raw_decode(tokens, start)
        except json.JSONDecodeError:
            return response
        if not isinstance(answer, dict):
            return response
        rest = _CLOSING_FENCE.sub("", tokens[end:].strip(), count=1).strip()
        rest = _COMMENT_LABEL.sub("", rest, count=1).strip()
        return {**response, "answer": answer, "comment": rest or None}


class TableItemsDescriptor(MatrixItemsDescriptor):
    def validate(self, value, instance):
        if isinstance(value, str) and value.startswith("{{") and value.endswith("}}"):
            return
        super().validate(value, instance)


class QuestionSideBySide(QuestionBase):
    """Ask several questions about each row using a separate scale or entry field per column.

    Answers map each row label to its cells by column key. Choice cells contain
    an option (or list for checkboxes). Entry cells map field keys to values.
    Optional cells may be omitted. Each required column needs an answer on every row.
    Set randomize_items=True to draw one row order across all columns per
    interview. Specify items_to_pin by exact row label for fixed references.
    With item_labels, use stable keys as question_items and answer by key.
    A template can select a nonempty subset of these keys after an earlier
    answer. Skip the table when no rows are eligible.
    """

    question_type = "side_by_side"
    question_text = QuestionTextDescriptor()
    question_items = TableItemsDescriptor()
    response_validator_class = SideBySideResponseValidator
    _response_model = None

    def __init__(
        self,
        question_name: str,
        question_text: str,
        question_items: list[str] | str,
        question_columns: list[dict],
        include_comment: bool = True,
        answering_instructions: str | None = None,
        question_presentation: str | None = None,
        randomize_items: bool = False,
        items_to_pin: list[str] | None = None,
        item_labels: dict[str, str] | None = None,
    ):
        self.question_name = question_name
        self.question_text = question_text
        self.question_items = question_items
        if isinstance(question_items, str) and not item_labels:
            raise QuestionCreationValidationError("Dynamic table rows require item_labels")
        if item_labels is not None:
            if (
                not isinstance(item_labels, dict) or not item_labels
                or not all(
                    isinstance(k, str) and k and not any(t in k for t in ("{{", "{%", "{#"))
                    and isinstance(v, str) and v for k, v in item_labels.items()
                )
                or isinstance(question_items, list) and set(item_labels) != set(question_items)
            ):
                raise QuestionCreationValidationError("Provide one label for every table row key")
            self._item_labels = dict(item_labels)
        self.question_columns = question_columns
        self.include_comment = include_comment
        self.answering_instructions = answering_instructions
        self.question_presentation = question_presentation
        if not isinstance(randomize_items, bool):
            raise QuestionCreationValidationError("randomize_items must be a boolean")
        if randomize_items:
            self._randomize_items = True
        if items_to_pin is not None:
            if (
                not isinstance(items_to_pin, list)
                or not isinstance(question_items, list)
                or any(not isinstance(item, str) or item not in question_items for item in items_to_pin)
                or len(set(items_to_pin)) != len(items_to_pin)
            ):
                raise QuestionCreationValidationError("Pin each table row by its unique label")
            if items_to_pin:
                self._items_to_pin = list(items_to_pin)

    @property
    def item_labels(self):
        return getattr(self, "_item_labels", None)

    @property
    def randomize_items(self) -> bool:
        return getattr(self, "_randomize_items", False)

    @property
    def items_to_pin(self) -> list[str]:
        return getattr(self, "_items_to_pin", [])

    @property
    def question_columns(self):
        return self._question_columns

    @question_columns.setter
    def question_columns(self, values):
        if not isinstance(values, list) or not values:
            raise QuestionCreationValidationError(
                "A side-by-side table needs response columns"
            )
        try:
            columns = [TableColumn.model_validate(v) for v in values]
        except ValidationError as exc:
            raise QuestionCreationValidationError(str(exc)) from exc
        if len({c.key for c in columns}) != len(columns):
            raise QuestionCreationValidationError("Column keys must be unique")
        self._question_columns = [c.model_dump(exclude_defaults=True) for c in columns]

    def _apply_function_dict(self, func, exclude_components=None):
        """Apply ``func`` to each column's label, options and field labels too.

        The shared walk hands each column to ``func`` whole, so templates in them
        weren't filled in: the model was shown a scenario's value, while the answer
        check still expected the template. Keys and kinds are left alone, since
        answers are stored by key.
        """
        if exclude_components is None:
            exclude_components = ["question_name", "question_type"]
        d = super()._apply_function_dict(
            func, [*exclude_components, "question_columns"]
        )
        if "question_columns" in exclude_components:
            return d

        def apply(column):
            applied = {**column, "label": func(column["label"])}
            if "options" in column:
                applied["options"] = [func(option) for option in column["options"]]
            if "fields" in column:
                applied["fields"] = [
                    {**field, "label": func(field["label"])}
                    for field in column["fields"]
                ]
            return applied

        d["question_columns"] = [apply(column) for column in d["question_columns"]]
        return d

    def create_response_model(self):
        rows = None if isinstance(self.question_items, str) else set(self.question_items)
        columns = {
            column["key"]: TableColumn.model_validate(column)
            for column in self.question_columns
        }
        required = {k for k, c in columns.items() if c.required}

        class TableResponse(BaseModel):
            model_config = ConfigDict(extra="forbid", strict=True)
            answer: dict[str, dict[str, Any]]
            comment: str | None = None
            generated_tokens: Any = None

            @model_validator(mode="after")
            def check_cells(self):
                if rows is None:
                    raise ValueError("Resolve table rows before validating an answer")
                if self.answer.keys() - rows or (
                    required and self.answer.keys() != rows
                ):
                    raise ValueError("Unexpected or missing table rows")
                for row, cells in self.answer.items():
                    if cells.keys() - columns.keys() or required - cells.keys():
                        raise ValueError(
                            f"Unexpected or missing columns in row {row!r}"
                        )
                    for key, value in cells.items():
                        if not columns[key].validate_cell(value):
                            raise ValueError(
                                f"Invalid value in row {row!r}, column {key!r}"
                            )
                return self

        return TableResponse

    def _simulate_answer(self, human_readable=False):
        if isinstance(self.question_items, str):
            raise ValueError("Resolve table rows before simulating an answer")
        def example_cell(column):
            if column["kind"] == "checkbox":
                return column["options"][:1]
            if column["kind"] in ("text", "number"):
                return dict.fromkeys(
                    (f["key"] for f in column["fields"]),
                    "Example" if column["kind"] == "text" else 1,
                )
            return column["options"][0]

        return {
            "answer": {
                row: {c["key"]: example_cell(c) for c in self.question_columns}
                for row in self.question_items
            }
        }

    def _markdown_answer(self, view):
        lines = [f"**Rows** — {md.option_list(self.question_items)}"]
        for column in self.question_columns:
            values = column.get("options") or [
                field["label"] for field in column["fields"]
            ]
            kind = column["kind"]
            required = ", required" if column.get("required") else ""
            lines.append(
                f"**{md.text(column['label'])}** ({kind}{required}) — {md.option_list(values)}"
            )
        return "\n\n".join(lines)

    @property
    def question_html_content(self):
        template = Environment(autoescape=True).from_string(
            """
        <table><thead><tr><th></th>{% for c in columns %}<th scope="col">{{ c.label }}</th>{% endfor %}</tr></thead>
        <tbody>{% for row in rows %}{% set ri = loop.index %}<tr><th scope="row">{{ labels.get(row, row) }}</th>
        {% for c in columns %}{% set name = question_name ~ '_' ~ ri ~ '_' ~ loop.index %}<td>
        {% if c.kind == 'dropdown' %}<select name="{{ name }}" aria-label="{{ row }} {{ c.label }}">
        <option value=""></option>{% for opt in c.options %}<option>{{ opt }}</option>{% endfor %}</select>
        {% elif c.kind in ('radio', 'checkbox') %}{% for opt in c.options %}
        <label><input name="{{ name }}" type="{{ c.kind }}" value="{{ opt }}">{{ opt }}</label>{% endfor %}
        {% else %}{% for field in c.fields %}<label>{{ field.label }}
        <input name="{{ name }}_{{ loop.index }}" type="{{ c.kind }}" {% if c.kind == 'number' %}step="any"{% endif %}></label>{% endfor %}
        {% endif %}</td>{% endfor %}</tr>{% endfor %}</tbody></table>"""
        )
        return template.render(
            question_name=self.question_name,
            rows=self.question_items if isinstance(self.question_items, list) else list(self.item_labels),
            labels=self.item_labels or {},
            columns=self.question_columns,
        )

    @classmethod
    @inject_exception
    def example(cls):
        return cls(
            question_name="activities",
            question_text="Describe each activity.",
            question_items=["Walking", "Cycling"],
            question_columns=[
                {
                    "key": "frequency",
                    "label": "Frequency",
                    "kind": "radio",
                    "options": ["Daily", "Weekly"],
                    "required": True,
                },
                {
                    "key": "distance",
                    "label": "Distance",
                    "kind": "number",
                    "fields": [{"key": "km", "label": "Kilometers"}],
                },
            ],
        )
