"""JSON shapes for the respondent form's draft and the submitted Humanize value."""

import math
import re
from datetime import date, datetime

TEXT = {"type": "string"}
NUMBER = {"type": "number", "minimum": -(2**53 - 1), "maximum": 2**53 - 1}


def array(item, **limits):
    return {"type": "array", "items": item, **limits}


def fields(properties, *, partial=False):
    return {
        "type": "object",
        "properties": properties,
        "additionalProperties": False,
        "required": [] if partial else list(properties),
    }


def choice_texts(options):
    """Labels used both by respondent controls and by their draft schema."""
    return [str(value) for value in options]


def contracts(q):
    kind = q["question_type"]
    opts = q.get("question_options", [])
    option = {"enum": opts}
    text_option = {"enum": choice_texts(opts)}
    count = {
        "minItems": q.get("min_selections", 0),
        "maxItems": q.get("max_selections", len(opts)),
    }
    number = {
        **NUMBER,
        "minimum": q.get("min_value", NUMBER["minimum"]),
        "maximum": q.get("max_value", NUMBER["maximum"]),
    }
    if kind in {"free_text", "edit", "email", "url", "date", "date_time"}:
        return TEXT, {**TEXT, "minLength": 1}
    if kind == "survey_message":
        return {"type": "null"}, {"const": "continued"}
    if kind == "numerical":
        return TEXT, number
    if kind == "numerical_range":
        return fields(dict.fromkeys(("min", "max"), TEXT)), fields(
            dict.fromkeys(("min", "max"), number)
        )
    if kind in {"yes_no", "multiple_choice", "likert_five", "linear_scale"}:
        return {"anyOf": [text_option, {"const": ""}]}, option
    if kind in {"dropdown", "checkbox", "top_k"}:
        if kind == "dropdown":
            count = {"minItems": 1, "maxItems": 1}
        return array(text_option, uniqueItems=True), array(
            option, uniqueItems=True, **count
        )
    if kind == "list":
        limit = {"maxItems": q["max_list_items"]} if "max_list_items" in q else {}
        return TEXT, array(TEXT, **limit)
    if kind in {"multiple_choice_with_other", "checkbox_with_other"}:
        labelled = {
            "anyOf": [
                option,
                {
                    "type": "string",
                    "pattern": "^" + re.escape(q["other_option_text"] + ": ") + ".+",
                },
            ]
        }
        if kind == "multiple_choice_with_other":
            return fields({"option": TEXT, "other_text": TEXT}), labelled
        draft = fields(
            {
                "options": array(option),
                "other_texts": array(TEXT),
                "other_selected": {"type": "boolean"},
            }
        )
        return draft, array(
            labelled,
            uniqueItems=True,
            minItems=count["minItems"],
            **({"maxItems": q["max_selections"]} if "max_selections" in q else {}),
        )
    if kind in {"matrix", "checkbox_matrix"}:
        raw = {"anyOf": [option, text_option]}
        submitted = option
        if kind == "checkbox_matrix":
            raw = array(text_option, uniqueItems=True)
            submitted = array(option, uniqueItems=True, **count)
        return fields(dict.fromkeys(q["question_items"], raw), partial=True), fields(
            dict.fromkeys(q["question_items"], submitted)
        )
    if kind == "demand":
        allocations = array(
            {**NUMBER, "minimum": 0},
            minItems=len(q["prices"]),
            maxItems=len(q["prices"]),
        )
        return allocations, allocations
    if kind == "budget":
        # The online form emits one single-key object for each filled allocation.
        return fields(dict.fromkeys(opts, TEXT), partial=True), array(
            {"anyOf": [fields({key: {**NUMBER, "minimum": 0}}) for key in opts]},
            maxItems=len(opts),
        )
    if kind == "rank":
        ranks = q.get("num_selections", len(opts))
        return array(
            option, minItems=len(opts), maxItems=len(opts), uniqueItems=True
        ), fields(
            dict.fromkeys(opts, {"type": "integer", "minimum": 1, "maximum": ranks}),
            partial=True,
        )
    if kind == "distribution":
        allocations = fields(
            dict.fromkeys(
                q["answer_keys"], {"type": "number", "minimum": 0, "maximum": 1}
            )
        )
        return allocations, allocations
    if kind == "dict":
        types = {
            "str": TEXT,
            "bool": {"type": "boolean"},
            "int": {**NUMBER, "type": "integer"},
            "float": NUMBER,
        }
        types.update({"list[" + k + "]": array(v) for k, v in types.copy().items()})
        types["list"] = array(TEXT)
        keys = q["answer_keys"]
        declared = q.get("value_types") or ["str"] * len(keys)
        if any(t not in types for t in declared):
            raise ValueError(
                f"{q['question_name']}: unsupported dictionary field type."
            )
        return (
            array(fields({"key": {"enum": keys}, "value": TEXT}), maxItems=len(keys)),
            fields({k: types[t] for k, t in zip(keys, declared)}),
        )
    raise ValueError(f"No offline response contract for {kind}.")


def conforms(value, schema):
    """Evaluate the small JSON Schema vocabulary generated by contracts()."""
    if "anyOf" in schema:
        return any(conforms(value, s) for s in schema["anyOf"])
    if "enum" in schema:
        return type(value) is not bool and value in schema["enum"]
    if "const" in schema:
        return value == schema["const"]
    kind = schema["type"]
    if kind == "string":
        return (
            isinstance(value, str)
            and len(value) >= schema.get("minLength", 0)
            and re.search(schema.get("pattern", ""), value) is not None
        )
    if kind in {"number", "integer"}:
        return (
            type(value) in (float, int)
            and schema.get("minimum", -math.inf)
            <= value
            <= schema.get("maximum", math.inf)
            and math.isfinite(value)
            and (kind == "number" or int(value) == value)
        )
    if kind == "array":
        return (
            isinstance(value, list)
            and schema.get("minItems", 0)
            <= len(value)
            <= schema.get("maxItems", math.inf)
            and all(conforms(item, schema["items"]) for item in value)
            and (not schema.get("uniqueItems") or len(set(value)) == len(value))
        )
    if kind == "object":
        return (
            isinstance(value, dict)
            and set(schema["required"]) <= value.keys() <= schema["properties"].keys()
            and all(conforms(v, schema["properties"][k]) for k, v in value.items())
        )
    return isinstance(value, bool) if kind == "boolean" else value is None


def valid_recorded_answer(q, value, draft=False):
    if not conforms(value, q["draft_schema" if draft else "answer_schema"]):
        return False
    if draft:
        return True
    kind = q["question_type"]
    if kind == "rank":
        return sorted(value.values()) == list(
            range(1, 1 + q.get("num_selections", len(q["question_options"])))
        )
    if kind == "budget":
        amounts = {k: v for entry in value for k, v in entry.items()}
        return (
            len(amounts) == len(value)
            and abs(sum(amounts.values()) - q["budget_sum"]) < 1e-5
        )
    if kind == "distribution":
        return abs(sum(value.values()) - 1) <= q["tolerance"]
    if kind == "numerical_range":
        return value["min"] <= value["max"]
    if kind in {"date", "date_time"}:
        try:
            if kind == "date":
                day = date.fromisoformat(value)
                return day.isoformat() == value and q.get(
                    "min_date", value
                ) <= value <= q.get("max_date", value)
            parse = lambda s: datetime.fromisoformat(s.replace("Z", "+00:00"))
            instant = parse(value)
            return instant.tzinfo is not None and parse(
                q.get("min_datetime", value)
            ) <= instant <= parse(q.get("max_datetime", value))
        except (ValueError, TypeError):
            return False
    if kind == "email":
        return re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", value) is not None
    if kind == "url":
        return re.match(r"^[a-zA-Z][\w+.\-]*:\S", value) is not None
    return True
