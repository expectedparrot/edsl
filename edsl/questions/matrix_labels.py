"""Display text for matrix rows, columns and cells, by stable answer key.

Answers, rules and piping use the keys in ``question_items`` and
``question_options``. Labels only change what is shown, so they can repeat and
can contain templates, while keys cannot.
"""

from __future__ import annotations

from typing import Any, Optional

from .exceptions import QuestionCreationValidationError


def _is_key(value: Any) -> bool:
    """Whether a value is non-empty text without a template."""
    return (
        isinstance(value, str)
        and bool(value)
        and not any(mark in value for mark in ("{{", "{%", "{#"))
    )


def check_labels(setting: str, labels: Any, keys: Any, *, allow_blank: bool = False) -> dict[str, str]:
    """Return a copy of ``labels`` after checking it against an axis of the matrix.

    A fixed axis needs exactly one label per key. A piped axis needs one for every
    key it could show, which can only be checked once it is resolved.

    >>> check_labels("item_labels", {"speed": "How fast?"}, ["speed"])
    {'speed': 'How fast?'}
    >>> check_labels("item_labels", {"speed": "How fast?"}, "{{ q0.answer }}")
    {'speed': 'How fast?'}
    >>> check_labels("item_labels", {"speed": "How fast?"}, ["speed", "care"])
    Traceback (most recent call last):
    ...
    edsl.questions.exceptions.QuestionCreationValidationError: ...
    """
    if (
        not isinstance(labels, dict)
        or not labels
        or not all(_is_key(key) for key in labels)
        or not all(isinstance(label, str) for label in labels.values())
    ):
        raise QuestionCreationValidationError(
            f"{setting} must map text keys, without templates, to text labels (got {labels})."
        )
    if setting == "column_labels" and not allow_blank and not all(label.strip() for label in labels.values()):
        raise QuestionCreationValidationError(
            f"column_labels cannot be blank (got {labels})."
        )
    if isinstance(keys, list):
        if set(keys) != set(labels):
            raise QuestionCreationValidationError(
                f"{setting} must have exactly one label for each of {keys} (got {list(labels)})."
            )
    elif isinstance(keys, dict):
        missing = [key for key in keys.get("add", []) if key not in labels]
        if missing:
            raise QuestionCreationValidationError(
                f"{setting} is missing a label for {missing}."
            )
    return dict(labels)


def check_cell_labels(labels: Any, items: Any, options: Any) -> dict[str, dict[str, str]]:
    """Return a copy of ``labels`` with every cell of a fixed grid, blank if left out.

    >>> check_cell_labels({"speed": {"1": "Slow", "2": "Fast"}}, ["speed"], ["1", "2"])
    {'speed': {'1': 'Slow', '2': 'Fast'}}
    >>> check_cell_labels({"speed": {"3": "Fast"}}, ["speed"], ["1", "2", "3"])
    {'speed': {'1': '', '2': '', '3': 'Fast'}}
    """
    if not (
        isinstance(items, list)
        and isinstance(options, list)
        and all(_is_key(key) for key in [*items, *options])
    ):
        raise QuestionCreationValidationError(
            "cell_labels needs fixed rows and columns with text keys."
        )
    if (
        not isinstance(labels, dict)
        or set(labels) != set(items)
        or not all(
            isinstance(row, dict)
            and set(row) <= set(options)
            and all(isinstance(text, str) for text in row.values())
            for row in labels.values()
        )
    ):
        raise QuestionCreationValidationError(
            "cell_labels must map every row key to text labels by column key, "
            'for example {"speed": {"1": "Slow", "2": "Fast"}}.'
        )
    return {
        item: {option: row.get(option, "") for option in options}
        for item, row in labels.items()
    }


def _visible(setting: str, labels: dict, keys: list) -> dict:
    missing = [key for key in keys if key not in labels]
    if missing:
        raise QuestionCreationValidationError(f"{setting} is missing a label for {missing}.")
    return {key: labels[key] for key in keys}


def keep_visible_labels(data: dict) -> None:
    """Drop the labels of rows and columns that a resolved question does not show.

    Changes the ``data`` dictionary but not the label dictionaries in it. An axis
    that is still a template is left alone.

    >>> data = {"question_items": ["b"], "item_labels": {"a": "A", "b": "B"}}
    >>> keep_visible_labels(data)
    >>> data["item_labels"]
    {'b': 'B'}
    """
    items, options = data.get("question_items"), data.get("question_options")
    if data.get("item_labels") and isinstance(items, list):
        data["item_labels"] = _visible("item_labels", data["item_labels"], items)
    if data.get("column_labels") and isinstance(options, list):
        data["column_labels"] = _visible("column_labels", data["column_labels"], options)
        # A checkbox matrix cannot ask for more columns than it shows.
        if data.get("max_selections") is not None:
            data["max_selections"] = min(data["max_selections"], len(options))
    if data.get("cell_labels") and isinstance(items, list) and isinstance(options, list):
        data["cell_labels"] = {
            item: _visible("cell_labels", row, options)
            for item, row in _visible("cell_labels", data["cell_labels"], items).items()
        }


class MatrixLabelsMixin:
    """The label settings shared by matrix and checkbox matrix.

    Each is stored only when set, so other questions serialize as they always have.
    """

    def _set_axis_labels(
        self, item_labels: Any, column_labels: Any, option_labels: Any,
        *, allow_blank_columns: bool = False,
    ) -> None:
        if item_labels is not None:
            self._item_labels = check_labels("item_labels", item_labels, self.question_items)
        if column_labels is not None:
            if option_labels:
                raise QuestionCreationValidationError(
                    "Use column_labels or option_labels, not both. column_labels replaces "
                    "the option shown; option_labels adds text beside it."
                )
            self._column_labels = check_labels(
                "column_labels", column_labels, self.question_options, allow_blank=allow_blank_columns
            )

    @property
    def item_labels(self) -> Optional[dict[str, str]]:
        """Text shown for each row key."""
        return getattr(self, "_item_labels", None)

    @property
    def column_labels(self) -> Optional[dict[str, str]]:
        """Text shown for each column key."""
        return getattr(self, "_column_labels", None)

    @property
    def cell_labels(self) -> Optional[dict[str, dict[str, str]]]:
        """Text shown in each cell, by row key and then column key."""
        return getattr(self, "_cell_labels", None)
