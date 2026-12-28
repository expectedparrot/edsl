"""Write-time checks that a claim value matches its question's declared type.

Ported from Epiq's original store (``Store._check_value_type``). The checks run when
a claim is written, never when the projection is rebuilt, so ledgers written before
these checks existed still load.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from datetime import date
from typing import Any
from urllib.parse import urlsplit

from .errors import KnowledgeBaseError
from .temporal import normalize

SCALAR_TYPES = {
    "Int",
    "Float",
    "Bool",
    "String",
    "URL",
    "Image",
    "Json",
    "Probability",
    "Date",
    "DateTime",
    "Year",
    "Interval[Date]",
}


def _error(message: str) -> KnowledgeBaseError:
    return KnowledgeBaseError("value_type_error", message)


def _finite_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def ref_kind(value_type: str) -> str | None:
    """The target kind of a ``Ref[Kind]`` type, or None for other types."""
    if value_type.startswith("Ref[") and value_type.endswith("]"):
        return value_type[4:-1]
    return None


def check_claim_value(
    value_type: str,
    definition: Mapping[str, Any],
    value: Any,
    entity_kinds: Mapping[str, str],
) -> None:
    """Raise ``value_type_error`` unless ``value`` fits the question.

    ``entity_kinds`` maps entity IDs to kinds, for checking references. A ``Ref``
    value is an entity ID, or a list of them; cardinality "one" allows a single ID
    (or a one-item list), "many" a non-empty list without duplicates.
    """
    cardinality = definition.get("cardinality", "one")
    target = ref_kind(value_type)
    if target is not None:
        identifiers = value if isinstance(value, list) else [value]
        if not identifiers or not all(
            isinstance(item, str) and item for item in identifiers
        ):
            raise _error(f"Expected {value_type} entity ID(s); received {value!r}")
        if cardinality != "many" and len(identifiers) != 1:
            raise KnowledgeBaseError(
                "cardinality_mismatch",
                f"{value_type} with cardinality one takes a single entity; received {value!r}",
            )
        if len(set(identifiers)) != len(identifiers):
            raise _error(f"Duplicate entity in {value_type} value: {value!r}")
        for identifier in identifiers:
            kind = entity_kinds.get(identifier)
            if kind is None:
                raise KnowledgeBaseError(
                    "entity_not_found",
                    f"{value_type} refers to an unknown entity: {identifier}",
                )
            if kind != target:
                raise _error(f"{value_type} cannot refer to {identifier}, a {kind}")
        return
    if cardinality == "many":
        if not isinstance(value, list) or not value:
            raise _error(
                f"Expected a non-empty list of {value_type}; received {value!r}"
            )
        for item in value:
            check_value(value_type, item)
        return
    check_value(value_type, value)


def check_value(value_type: str, value: Any) -> None:
    """Raise ``value_type_error`` unless ``value`` is a valid single ``value_type``."""
    if value_type == "Probability":
        if not _finite_number(value) or not 0 <= value <= 1:
            raise _error(f"Expected Probability between 0 and 1; received {value!r}")
    elif value_type.startswith("Distribution[") and value_type.endswith("]"):
        _check_distribution(value_type[13:-1], value)
    elif value_type.startswith("Enum[") and value_type.endswith("]"):
        choices = [part.strip() for part in value_type[5:-1].split(",")]
        if value not in choices:
            raise _error(f"Expected one of {choices}; received {value!r}")
    elif value_type.startswith("Quantity[") and value_type.endswith("]"):
        if not _finite_number(value):
            raise _error(f"Expected finite {value_type} number; received {value!r}")
    elif value_type == "Int":
        if not isinstance(value, int) or isinstance(value, bool):
            raise _error(f"Expected Int; received {value!r}")
    elif value_type == "Float":
        if not _finite_number(value):
            raise _error(f"Expected finite Float; received {value!r}")
    elif value_type == "Bool":
        if not isinstance(value, bool):
            raise _error(f"Expected Bool; received {value!r}")
    elif value_type == "String":
        if not isinstance(value, str):
            raise _error(f"Expected String; received {value!r}")
    elif value_type == "URL":
        parsed = urlsplit(value) if isinstance(value, str) else None
        if (
            parsed is None
            or parsed.scheme not in {"http", "https"}
            or not parsed.netloc
        ):
            raise _error(f"Expected absolute HTTP(S) URL; received {value!r}")
    elif value_type == "Image":
        if not isinstance(value, str) or not value.strip() or "\x00" in value:
            raise _error(f"Expected image URL or path; received {value!r}")
        scheme = urlsplit(value).scheme
        # A one-letter scheme is a Windows drive ("C:\\images\\a.png"), i.e. a path.
        if scheme and len(scheme) > 1 and scheme not in {"http", "https", "file"}:
            raise _error(
                f"Expected HTTP(S), file URL, or image path; received {value!r}"
            )
    elif value_type == "Date":
        _check_date(value)
    elif value_type == "DateTime":
        try:
            if not isinstance(value, str) or len(value) <= 10:
                raise ValueError
            normalize(value, field="DateTime value")
        except (ValueError, KnowledgeBaseError) as error:
            raise _error(
                f"Expected timezone-aware ISO DateTime; received {value!r}"
            ) from error
    elif value_type == "Year":
        if (
            not isinstance(value, int)
            or isinstance(value, bool)
            or not 1 <= value <= 9999
        ):
            raise _error(f"Expected Year integer 1..9999; received {value!r}")
    elif value_type == "Interval[Date]":
        if (
            not isinstance(value, dict)
            or set(value) - {"start", "end"}
            or "start" not in value
        ):
            raise _error("Expected Interval[Date] object with start and optional end")
        _check_date(value["start"])
        if value.get("end") is not None:
            _check_date(value["end"])
            if value["end"] <= value["start"]:
                raise _error("Interval end must be after start")
    elif value_type != "Json":
        raise _error(f"Unknown value type: {value_type}")


def _check_date(value: Any) -> None:
    try:
        if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
            raise ValueError
    except ValueError as error:
        raise _error(f"Expected ISO Date YYYY-MM-DD; received {value!r}") from error


def _check_distribution(inner_type: str, value: Any) -> None:
    if not isinstance(value, dict):
        raise _error("A distribution must be a JSON object")
    kind = value.get("kind")
    if inner_type == "Float" and kind in {"empirical", "weighted_empirical"}:
        samples = value.get("samples")
        if not isinstance(samples, list) or not samples:
            raise _error("An empirical distribution needs samples")
        if not all(_finite_number(sample) for sample in samples):
            raise _error("Distribution samples must be finite numbers")
        if kind == "weighted_empirical":
            weights = value.get("weights")
            if not isinstance(weights, list) or len(weights) != len(samples):
                raise _error("Distribution weights must match the samples")
            if not all(
                _finite_number(weight) and weight >= 0 for weight in weights
            ) or not (math.isclose(sum(weights), 1.0, rel_tol=0, abs_tol=1e-9)):
                raise _error("Distribution weights must be nonnegative and sum to 1")
        return
    if (
        inner_type.startswith("Enum[")
        and inner_type.endswith("]")
        and kind == "categorical"
    ):
        choices = {part.strip() for part in inner_type[5:-1].split(",")}
        probabilities = value.get("probabilities")
        if not isinstance(probabilities, dict) or set(probabilities) != choices:
            raise _error(
                f"Categorical distribution must define exactly {sorted(choices)}"
            )
        values = list(probabilities.values())
        if not all(
            _finite_number(item) and item >= 0 for item in values
        ) or not math.isclose(sum(values), 1.0, rel_tol=0, abs_tol=1e-9):
            raise _error("Categorical probabilities must be nonnegative and sum to 1")
        return
    raise _error(f"Unsupported {kind!r} distribution for {inner_type}")
