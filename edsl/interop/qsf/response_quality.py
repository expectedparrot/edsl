"""Read trusted response-quality inputs without generating or sampling scores."""

from ...coop.response_quality import QUALITY_FIELDS, QUALITY_FLAGS
from .treatment import numeric_field_predicate, supported_field_metadata


def quality_key(field):
    """Some exports append one left-to-right mark to a score reference."""
    if isinstance(field, str):
        key = field.removesuffix("\u200e")
        if key in QUALITY_FIELDS and (key == field or key not in QUALITY_FLAGS):
            return key
    return None


def quality_sources(reads, spellings, options):
    """Use explicit platform settings only when no field writer exists."""
    implicit, ordered = {}, set()
    for key, terms in reads.items():
        if spellings[key.casefold() + "\u200e"]:
            continue
        if not all(quality_predicate(t, "score") for t in terms):
            continue
        if all(t.get("Operator") in (
            "GreaterThan", "LessThan", "GreaterThanOrEqual", "LessThanOrEqual"
        ) for t in terms):
            ordered.add(key)
        if spellings[key.casefold()] or any(t["LeftOperand"] != key for t in terms):
            continue
        option = {
            "Q_BallotBoxStuffing": "BallotBoxStuffingPrevention",
            "Q_RecaptchaScore": "RecaptchaV3",
        }.get(key, "RelevantID")
        if options.get(option) is True or options.get(option) in ("true", "True"):
            implicit[key] = option
    return implicit, ordered


def quality_inputs(node, routing, spellings, ordered):
    """Only bind an unambiguous, visible root declaration at its own position."""
    if (
        node.type != "embedded_data" or node.children
        or node.raw.keys() - {"Type", "FlowID", "EmbeddedData", "Description"}
    ):
        return
    for entry in node.raw.get("EmbeddedData") or []:
        if not isinstance(entry, dict):
            continue
        key = entry.get("Field")
        if (
            isinstance(key, str) and key in QUALITY_FIELDS and key in routing
            and spellings[key.casefold()] == 1
            and entry.get("Type") == "Recipient" and entry.get("Value") is None
            and not spellings[key.casefold() + "\u200e"]
            and (
                entry.get("VariableType") == ("String" if key in QUALITY_FLAGS else "Scale")
                or (key in ordered and entry.get("VariableType") == "String")
            )
            and not entry.get("DataVisibility")
            and entry.get("AnalyzeText") in (None, False)
            and supported_field_metadata(entry)
        ):
            yield key


def quality_expression(key):
    """Return -1 for missing/invalid local input. The caller stops on that value."""
    prefix = "{% set v = (scenario | default({}))[" + repr(key) + "] %}"
    if key in QUALITY_FLAGS:
        return prefix + "{{ 1 if v is true else (0 if v is false else -1) }}"
    upper = "v <= 1" if key == "Q_RecaptchaScore" else "v - v == 0"
    return prefix + "{{ v if v is number and v is not boolean and v >= 0 and " + upper + " else -1 }}"


def quality_predicate(test, name):
    if test.get("Operator") in ("Empty", "NotEmpty"):
        return None
    if quality_key(test["LeftOperand"]) in QUALITY_FLAGS:
        value = test.get("RightOperand")
        if value not in ("True", "False", "1", "0") or test.get("Operator") not in ("EqualTo", "NotEqualTo"):
            return None
        test = dict(test, RightOperand="1" if value in ("True", "1") else "0")
    return numeric_field_predicate(test, name)
