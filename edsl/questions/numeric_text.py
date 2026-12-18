"""Decimal limits for text answers whose spelling must survive validation."""

import re
from decimal import Decimal, localcontext

_DECIMAL = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)")
_OPERATORS = {"gt": ">", "gte": ">=", "lt": "<", "lte": "<="}


def numeric_text_range(spec):
    """Keep limits as literal decimal strings, including across JSON transports."""
    if not isinstance(spec, dict) or spec.keys() - {*_OPERATORS, "enabled"}:
        raise ValueError("Expected a numeric range with gt, gte, lt or lte")
    low = spec.keys() & {"gt", "gte"}
    high = spec.keys() & {"lt", "lte"}
    if len(low) > 1 or len(high) > 1 or not (low or high):
        raise ValueError("Supply at most one lower and one upper limit")
    result = {}
    for key, value in spec.items():
        if key == "enabled":
            if not isinstance(value, str) or not (
                value in ("True", "False") or (value.startswith("{{") and value.endswith("}}"))
            ):
                raise ValueError("enabled must be a Boolean template")
        elif not isinstance(value, (str, int, float)) or not _DECIMAL.fullmatch(str(value)):
            raise ValueError("Expected a decimal limit")
        result[key] = str(value)
    if low and high:
        a, b = Decimal(result[next(iter(low))]), Decimal(result[next(iter(high))])
        if a > b or (a == b and ("gt" in result or "lt" in result)):
            raise ValueError("Empty numeric range")
    return result


def range_hint(spec):
    return "Enter a number " + " and ".join(
        f"{symbol} {spec[key]}" for key, symbol in _OPERATORS.items() if key in spec
    )


def example_numeric_text(spec):
    """Choose an interior value without rounding onto an excluded endpoint."""
    low, high = spec.get("gt", spec.get("gte")), spec.get("lt", spec.get("lte"))
    with localcontext() as context:
        context.prec = len(low or "") + len(high or "") + 4
        if high is None:
            return format(Decimal(low) + 1, "f")
        if low is None:
            return format(Decimal(high) - 1, "f")
        return format((Decimal(low) + Decimal(high)) / 2, "f")


def validate_numeric_text(value, spec):
    """Compare without rounding the submitted text or normalizing its spelling."""
    if spec.get("enabled") == "False":
        return value
    if spec.get("enabled", "True") != "True":
        raise ValueError("Render the numeric range before checking the answer")
    if not isinstance(value, str) or not _DECIMAL.fullmatch(value.strip()):
        raise ValueError(range_hint(spec))
    number = Decimal(value.strip())
    if (
        ("gt" in spec and number <= Decimal(spec["gt"]))
        or ("gte" in spec and number < Decimal(spec["gte"]))
        or ("lt" in spec and number >= Decimal(spec["lt"]))
        or ("lte" in spec and number > Decimal(spec["lte"]))
    ):
        raise ValueError(range_hint(spec))
    return value
