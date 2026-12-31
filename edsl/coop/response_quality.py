"""Typed inputs supplied by a response-quality provider at attempt creation."""

from typing import Literal, get_args

ResponseQualityField = Literal[
    "Q_BallotBoxStuffing",
    "Q_RelevantIDDuplicate",
    "Q_RecaptchaScore",
    "Q_RelevantIDDuplicateScore",
    "Q_RelevantIDFraudScore",
]

QUALITY_FIELDS = frozenset(get_args(ResponseQualityField))
QUALITY_FLAGS = frozenset({"Q_BallotBoxStuffing", "Q_RelevantIDDuplicate"})


def quality_value_valid(field: str, value: object) -> bool:
    """Require native booleans or finite, nonnegative scores. Zero is a value."""
    if field in QUALITY_FLAGS:
        return type(value) is bool
    if field not in QUALITY_FIELDS or type(value) not in (int, float):
        return False
    if field == "Q_RecaptchaScore":
        return 0 <= value <= 1
    return 0 <= value < float("inf")
