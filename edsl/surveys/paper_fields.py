"""Compile a logical paper question into independently readable marks and boxes.

Only layout data travels in a PDF. Never load a question or execute a validator
from a PDF. The collector validates against the original, registered survey.
"""

import csv
import io
import math
import re

GRIDS = {"matrix", "checkbox_matrix", "matrix_with_text", "rank"}
OTHER = {"multiple_choice_with_other", "checkbox_with_other"}
RECORDS = {"dict", "extract", "pydantic"}
TABLES = {"numerical_range", "budget", "demand", "distribution"}
WRITING = {"numerical", "date", "date_time", "email", "url", "edit", "markdown"}
EXTENDED = (
    GRIDS
    | OTHER
    | RECORDS
    | TABLES
    | WRITING
    | {"survey_message", "top_k", "dropdown", "list"}
)


def _record_columns(q):
    if q.question_type == "pydantic":
        schema = q.user_pydantic_model.model_json_schema()
    else:
        root = q.response_model.model_json_schema()
        answer = root["properties"]["answer"]
        schema = root.get("$defs", {}).get(
            answer.get("$ref", "").split("/")[-1], answer
        )
    columns = []
    descriptions = getattr(q, "value_descriptions", None) or []
    for i, (key, spec) in enumerate(schema.get("properties", {}).items()):
        fmt = spec.get("type")
        if fmt == "array" and spec.get("items", {}).get("type") in (
            "string",
            "integer",
            "number",
        ):
            fmt = "array"
        elif fmt not in ("string", "integer", "number", "boolean"):
            return []
        label = descriptions[i] if i < len(descriptions) else spec.get("description")
        if q.question_type == "extract":
            label = None  # Template values are examples, not respondent instructions.
        label = f"{key} - {label}" if label else key
        if fmt == "array":
            label += " (comma separated)"
        elif fmt == "boolean":
            label += " (yes/no)"
        elif fmt in ("integer", "number"):
            label += f" ({fmt})"
        if spec.get("enum"):
            label += " / " + " / ".join(map(str, spec["enum"]))
        if key not in schema.get("required", []):
            label += " (optional)"
        columns.append((key, label, fmt))
    return columns


def _static(values):
    return (
        isinstance(values, (list, tuple))
        and bool(values)
        and all(isinstance(v, (int, float, str)) and str(v).strip() for v in values)
        and len({str(v) for v in values}) == len(values)
    )


def supports(q):
    """Unresolved or structurally ambiguous fields continue in the browser."""
    k = q.question_type
    if k not in EXTENDED:
        return False
    data = q.to_dict(add_edsl_version=False)
    if "{{" in str(data) or "{%" in str(data):
        return False
    if k in GRIDS | OTHER | {"dropdown", "top_k", "budget"}:
        if not _static(q.question_options):
            return False
    if k in GRIDS - {"rank"} and not _static(q.question_items):
        return False
    if k == "rank":
        return not q.choice_fields and 1 <= q.num_selections <= min(
            12, len(q.question_options)
        )
    if k in GRIDS:
        return len(q.question_options) <= 12
    if k == "dropdown":
        return len(q.question_options) <= 20
    if k in OTHER:
        return not any(
            str(o) == q.other_option_text
            or str(o).startswith(q.other_option_text + ":")
            for o in q.question_options
        )
    if k in RECORDS:
        return bool(_record_columns(q))
    if k == "edit":
        return isinstance(q.text_to_edit, str) and bool(q.text_to_edit.strip())
    if k == "list":
        return (
            0
            < (
                q.max_list_items
                if q.max_list_items is not None
                else max(5, q.min_list_items or 0)
            )
            <= 20
        )
    if k == "distribution":
        return len(q.answer_keys) <= 20
    return True


def plan(q, settings):
    """Return instructions and the ordered physical fields for a single question."""
    k, name = q.question_type, q.question_name
    parts = []
    hint = ""

    def write(label="", key=None, fmt="string", lines=1):
        parts.append(
            dict(
                kind="free_text",
                label=label,
                key=key,
                format=fmt,
                lines=lines,
                options=None,
                bubbles=[],
            )
        )

    def choose(options, label="", key=None, multi=False):
        parts.append(
            dict(
                kind="checkbox" if multi else "multiple_choice",
                label=label,
                key=key,
                options=list(options),
                bubbles=[],
            )
        )

    if k == "survey_message":
        pass
    elif k in OTHER | {"top_k", "dropdown"}:
        options = list(map(str, q.question_options))
        multi = k in {"top_k", "checkbox_with_other"}
        if k in OTHER:
            options.append(q.other_option_text)
        choose(options, multi=multi)
        hint = "Fill one circle."
        if multi:
            lo, hi = q.min_selections or 0, q.max_selections
            hint = (
                f"Select exactly {lo}."
                if lo == hi
                else f"Select {lo} to {hi or len(options)}."
            )
        if k in OTHER:
            write("If selected, specify here", lines=2 if multi else 1)
            if multi:
                hint += " Separate additional answers with commas."
    elif k == "rank":
        hint = f"Rank {q.num_selections} options. Use each rank once, starting with 1. Mark at most one per row."
        for option in q.question_options:
            choose(range(1, q.num_selections + 1), str(option), str(option))
    elif k in GRIDS:
        multi = k == "checkbox_matrix"
        hint = (
            f"Select {q.min_selections} to {q.max_selections} per row."
            if multi
            else "Fill one circle in each row."
        )
        for key in q.question_items:
            choose(q.question_options, key, key, multi)
            if key in getattr(q, "items_with_text", []):
                write(f"{key} - optional comment", key)
    elif k == "numerical" and settings.get("digits"):
        n = settings["digits"]
        hint = (
            f"Whole number, {n} digits. Fill one circle per row. Include leading zeros."
        )
        for i in range(n):
            choose(range(10), f"Digit {i+1}", i)
    elif k in {"date", "date_time"}:
        hint = "Use year, month and day."
        write("Date (YYYY-MM-DD)")
        if k == "date_time":
            hint += " Give local time and the difference from UTC (New York in winter is 5 hours behind, -05:00)."
            write("Time (24-hour HH:MM)")
            write("UTC offset (e.g. -04:00)")
    elif k in WRITING:
        hint = {
            "email": "Write your complete email address.",
            "url": "Include https:// or http://.",
            "markdown": "Write the Markdown source, including formatting symbols.",
            "edit": (
                "Use proofreading marks on the text below. Insert with ^, strike through deletions, "
                "write replacements above the line and mark a swap with tr. Write STET to cancel a change. "
                "If unchanged, write OK. Use the lines below for longer revisions."
            ),
        }.get(k, "Write a number.")
        write(
            fmt="number" if k == "numerical" else "string",
            lines=settings.get(
                "writing_lines", 5 if k == "markdown" else 3 if k == "edit" else 1
            ),
        )
        if k == "edit":
            parts[0]["source"] = q.text_to_edit
            parts[0]["label"] = "Apply the marks and enter the complete revision."
    elif k == "list":
        n = (
            q.max_list_items
            if q.max_list_items is not None
            else max(q.min_list_items or 0, 5)
        )
        hint = "Write one item per line."
        if q.min_list_items:
            hint += f" Give at least {q.min_list_items}."
        for i in range(n):
            write(str(i + 1), i)
    elif k in TABLES:
        if k == "numerical_range":
            keys = ["min", "max"]
            hint = "Enter both endpoints, minimum first."
        elif k == "demand":
            keys = [
                f"${price:.2f}" if round(price, 2) == price else f"${price}"
                for price in q.prices
            ]
            hint = "Enter the quantity at each price. Use 0 for none."
        elif k == "distribution":
            keys = q.answer_keys
            hint = "Enter percentages totaling 100. Write 0 for none."
        else:
            keys = q.question_options
            hint = f"Enter amounts totaling {q.budget_sum}. Write 0 for none."
        for key in keys:
            caption = (
                {"min": "Minimum", "max": "Maximum"}[key]
                if k == "numerical_range"
                else str(key)
            )
            write(caption + (" (%)" if k == "distribution" else ""), str(key), "number")
    elif k in RECORDS:
        hint = "Complete the following fields."
        for key, label, fmt in _record_columns(q):
            write(label, key, fmt)
    else:
        raise ValueError(f"Unsupported paper type: {k}")
    for lo, hi in (
        ("min_value", "max_value"),
        ("min_date", "max_date"),
        ("min_datetime", "max_datetime"),
    ):
        if k in {"numerical", "numerical_range", "date", "date_time"}:
            for attr, caption in ((lo, "Minimum"), (hi, "Maximum")):
                if getattr(q, attr, None) is not None:
                    hint += f"  {caption}: {getattr(q,attr)}."
    for i, part in enumerate(parts):
        part["name"] = name if len(parts) == 1 else f"{name}.{i+1}"
    return hint, parts


def physical_fields(fields):
    """Flatten a registered layout for recognition, transcription and review."""
    for field in fields:
        for part in field.get("parts", [field]):
            yield dict(part, page=field["page"]) if "parts" in field else part


def _csv(values):
    out = io.StringIO()
    csv.writer(out).writerow(values)
    return out.getvalue().rstrip("\r\n")


def split_answer(field, answer):
    """Map a logical synthetic response to the ordered parts of a fillable proof."""
    parts, k = field["parts"], field["kind"]
    if answer is None:
        return [None] * len(parts)
    if k == "survey_message":
        if answer != "continued":
            raise ValueError("Messages take no answer.")
        return []
    if k == "rank":
        if isinstance(answer, list):
            if len(set(answer)) != len(answer):
                raise ValueError("Duplicate ranked choice.")
            answer = {str(o): i + 1 for i, o in enumerate(answer)}
        if (
            not isinstance(answer, dict)
            or sorted(answer.values()) != parts[0]["options"]
        ):
            raise ValueError("Use each rank exactly once.")
    if k == "dropdown":
        if isinstance(answer, list):
            if len(answer) != 1:
                raise ValueError("Choose one dropdown option.")
            answer = answer[0]
        return [answer]
    if k == "top_k":
        if (
            not isinstance(answer, list)
            or len(set(answer)) != field["count"]
            or len(answer) != field["count"]
        ):
            raise ValueError("Select the required number of distinct options.")
        return [answer]
    if k in OTHER:
        other = parts[0]["options"][-1]
        multi = k == "checkbox_with_other"
        picks = answer if multi else [answer]
        if not isinstance(picks, list):
            raise ValueError("Expected a list of choices.")
        standard, custom = [], []
        for pick in picks:
            if isinstance(pick, str) and pick.startswith(other + ":"):
                custom.append(pick.partition(":")[2].strip())
            else:
                standard.append(pick)
        if custom:
            standard.append(other)
        return [
            standard if multi else standard[0],
            (_csv(custom) if multi else custom[0]) if custom else None,
        ]
    if k == "numerical" and parts[0]["options"]:
        if type(answer) is not int or not 0 <= answer < 10 ** len(parts):
            raise ValueError("Number does not fit the digit grid.")
        return list(map(int, str(answer).zfill(len(parts))))
    if k == "date_time":
        import re

        match = re.fullmatch(
            r"(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?)(Z|[+-]\d{2}:\d{2})",
            str(answer),
        )
        if not match:
            raise ValueError("Use an ISO date and time with UTC offset.")
        return list(match.groups())
    if k in WRITING:
        return [str(answer) if k == "numerical" else answer]
    if (
        k in {"budget", "demand"}
        and isinstance(answer, list)
        and all(isinstance(x, dict) and len(x) == 1 for x in answer)
    ):
        answer = {str(key): v for row in answer for key, v in row.items()}
    if k in {"budget", "demand", "list"} and isinstance(answer, list):
        if len(answer) > len(parts) or (k != "list" and len(answer) != len(parts)):
            raise ValueError("Wrong number of entries.")
        return [str(v) for v in answer] + [None] * (len(parts) - len(answer))
    if not isinstance(answer, dict) or set(answer) - {p["key"] for p in parts}:
        raise ValueError(f"Expected named fields for {field['name']}.")
    values = []
    for p in parts:
        v = answer.get(p["key"])
        if k == "matrix_with_text" and isinstance(v, dict):
            v = v.get("choice" if p["options"] else "text")
        if v is not None and not p["options"]:
            if k == "distribution":
                from decimal import Decimal

                v = Decimal(str(v)) * 100
            v = _csv(v) if isinstance(v, list) else str(v)
        values.append(v)
    return values


def _parse(part, value):
    if value is None or value == "":
        return None
    if part["options"]:
        choices = value if part["kind"] == "checkbox" else [value]
        if not isinstance(choices, list) or any(
            not any(type(v) is type(o) and v == o for o in part["options"])
            for v in choices
        ):
            raise ValueError("Check the marked options.")
        if len(set(choices)) != len(choices):
            raise ValueError("Duplicate selection.")
        return value
    fmt = part["format"]
    if fmt == "array":
        return next(csv.reader([str(value)], skipinitialspace=True))
    if fmt == "boolean":
        if str(value).lower() not in ("true", "false", "yes", "no"):
            raise ValueError("Write yes or no.")
        return str(value).lower() in ("true", "yes")
    if fmt in ("integer", "number"):
        if isinstance(value, bool):
            raise ValueError("Enter a number.")
        if not isinstance(value, (int, float, str)) or (
            fmt == "integer" and isinstance(value, float) and not value.is_integer()
        ):
            raise ValueError("Enter a valid number.")
        number = (
            int(value)
            if fmt == "integer" or str(value).lstrip("+-").isdigit()
            else float(value)
        )
        if not math.isfinite(number):
            raise ValueError("Enter a finite number.")
        return number
    if not isinstance(value, str):
        raise ValueError("Enter text.")
    return value


def join_answer(field, values):
    """Collect physical answers into one logical value, before survey validation."""
    if "parts" not in field:
        return values[field["name"]]
    parts, k = field["parts"], field["kind"]
    if k == "survey_message":
        return "continued"
    data = [_parse(p, values[p["name"]]) for p in parts]
    if all(v in (None, []) for v in data) and k != "checkbox_matrix":
        return None
    if k == "rank":
        pairs = [(v, p["key"]) for p, v in zip(parts, data) if v is not None]
        if sorted(v for v, _ in pairs) != parts[0]["options"]:
            raise ValueError("Use every rank exactly once.")
        return [o for _, o in sorted(pairs)]
    if k == "top_k":
        if len(data[0]) != field["count"]:
            raise ValueError(f"Select exactly {field['count']}.")
        return data[0]
    if k == "dropdown":
        return [data[0]]
    if k in OTHER:
        picks, text = data
        other = parts[0]["options"][-1]
        multi = k == "checkbox_with_other"
        choices = (picks or []) if multi else [picks]
        if (other in choices) != bool(text and text.strip()):
            raise ValueError("Check the Other mark and its write-in.")
        result = [v for v in choices if v != other]
        if text:
            custom = (
                next(csv.reader([text], skipinitialspace=True)) if multi else [text]
            )
            if not all(x.strip() for x in custom):
                raise ValueError("Check the Other text.")
            result.extend(f"{other}: {x.strip()}" for x in custom)
        return result if multi else result[0]
    if k == "numerical" and parts[0]["options"]:
        if None in data:
            raise ValueError("Fill every digit, including leading zeros.")
        return int("".join(map(str, data)))
    if k == "date_time":
        if None in data:
            raise ValueError("Complete the date, time and UTC offset.")
        day, time, offset = (v.strip() for v in data)
        if re.fullmatch(r"[+-][0-9]:[0-9]{2}", offset):
            offset = offset[0] + "0" + offset[1:]
        return f"{day}T{time}{offset}"
    if k in WRITING:
        return data[0]
    if k == "list":
        return [v for v in data if v is not None]
    if k in TABLES and None in data:
        raise ValueError("Complete every entry. Use 0 for none.")
    if k in {"budget", "demand"}:
        return data
    result = {}
    for p, v in zip(parts, data):
        key = p["key"]
        if k == "matrix_with_text" and not p["options"]:
            result[key] = {"choice": result[key], "text": v}
        elif k == "distribution":
            result[key] = v / 100
        elif k in RECORDS and v is None:
            continue
        else:
            result[key] = v
    return result
