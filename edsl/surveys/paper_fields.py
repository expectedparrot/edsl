"""Compile a logical paper question into independently readable marks and boxes.

Only layout data travels in a PDF. Never load a question or execute a validator
from a PDF. The collector validates against the original, registered survey.
"""

import csv
import io
from contextlib import contextmanager
from contextvars import ContextVar
import math
import json
from fractions import Fraction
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
    | {"survey_message", "top_k", "dropdown", "list", "side_by_side", "drawing"}
)



_PRINTED_GEOMETRY = ContextVar("paper_printed_geometry", default=False)


@contextmanager
def printed_geometry():
    """Allow locked drawing lines on paper, for readers that subtract the blank form."""
    token = _PRINTED_GEOMETRY.set(True)
    try:
        yield
    finally:
        _PRINTED_GEOMETRY.reset(token)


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


def supports(q, settings=None):
    """Unresolved or structurally ambiguous fields continue in the browser."""
    k = q.question_type
    if k not in EXTENDED:
        return False
    data = q.to_dict(add_edsl_version=False)
    if "{{" in str(data) or "{%" in str(data):
        return False
    if any(data.get(setting) for setting in ("item_labels", "column_labels", "cell_labels")):
        # The printed grid shows rows and options, which here are keys, not wording.
        return False
    if k == "drawing" and q.initial_lines and not _PRINTED_GEOMETRY.get():
        # Locked geometry must never be read as respondent ink. Only a reader that
        # subtracts the blank form (paper_local) can print it.
        return False
    if k in GRIDS | OTHER | {"dropdown", "top_k", "budget"}:
        if not _static(q.question_options):
            return False
    if k in GRIDS - {"rank"} and not _static(q.question_items):
        return False
    if k == "rank":
        limit = 20 if (settings or {}).get("layout") == "boxes" else 12
        return not q.choice_fields and 1 <= q.num_selections <= min(
            limit, len(q.question_options)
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


def print_settings(q, schema):
    config = (schema.get("questions") or {}).get(q.question_name) or {}
    settings = dict(config.get("paper") or {})
    widget = config.get("format") or {}
    if (
        q.question_type == "numerical"
        and settings.get("layout") != "lines"
        and not settings.get("digits")
        and widget.get("type") == "slider"
    ):
        settings.update(widget)
    elif q.question_type == "numerical" and settings.get("layout") in {"x", "bubbles"}:
        if q.min_value is None or q.max_value is None:
            raise ValueError(
                f"Set slider bounds for {q.question_name} before printing a scale."
            )
        settings.update(type="slider", min=q.min_value, max=q.max_value, step=1)
    if q.question_type == "numerical_range" and settings.get("layout") == "bracket":
        for side in ("min", "max"):
            if settings.get(side) is None:
                settings[side] = getattr(q, side + "_value", None)
            if settings[side] is None:
                raise ValueError(
                    f"Set both bounds for {q.question_name} to print a bracket."
                )
    return settings


def _axis(settings):
    lo, hi, step = (
        Fraction(str(settings.get(k, default)))
        for k, default in (("min", 0), ("max", 100), ("step", 1))
    )
    if step <= 0 or hi <= lo or step > hi - lo:
        raise ValueError("Check the slider bounds and step.")
    intervals = (hi - lo) // step
    if intervals > 10**9:
        raise ValueError("Choose a larger slider step.")
    axis = dict(start=float(lo), step=float(step), intervals=intervals)
    axis["end"] = axis_value(axis, intervals)
    if axis_value(axis, 0) == axis_value(axis, 1) or axis_value(
        axis, intervals
    ) == axis_value(axis, intervals - 1):
        raise ValueError("Slider positions must be distinct.")
    return axis


def axis_value(axis, index):
    value = Fraction(str(axis["start"])) + index * Fraction(str(axis["step"]))
    return int(value) if value.denominator == 1 else float(value)


def axis_index(axis, value):
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise ValueError("Enter a number on the scale.")
    try:
        index = (Fraction(str(value)) - Fraction(str(axis["start"]))) / Fraction(
            str(axis["step"])
        )
    except (ValueError, ZeroDivisionError):
        raise ValueError("Enter a number on the scale.") from None
    if index.denominator != 1 or not 0 <= index <= axis["intervals"]:
        raise ValueError(
            "Choose a value on the printed scale using the requested step."
        )
    return int(index)


def _ticks(axis):
    count = axis["intervals"] + 1
    if count > 120:
        raise ValueError(
            "More than 120 slider positions. Use a numerical write-in or collect online."
        )
    ticks = [axis_value(axis, i) for i in range(count)]
    if len(set(ticks)) != count:
        raise ValueError("Slider positions must be distinct.")
    return ticks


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

    layout = settings.get("layout")
    if k == "free_text":
        write(lines=settings.get("writing_lines", 3))
        if layout == "grid":
            parts[0]["grid"] = True
        elif layout == "phone":
            hint = "Include + and the country code. Write one character per box."
            parts[0].update(cells=[4, 3, 3, 3, 3], format="phone")
        else:
            hint = "Write one character per box."
            parts[0].update(cells=True, format="characters")
    elif k == "drawing":
        hint = "Draw inside the frame."
        for line in q.lines or [None]:
            write(
                line.get("label", line["name"]) if line else "",
                line["name"] if line else None,
                "drawing",
            )
            parts[-1]["plot"] = dict(x=q.x_range, y=q.y_range, background=q.background)
    elif k == "side_by_side":
        hint = "Fill one circle per group unless marked 'select all'. Write in the remaining cells. * Required."
        for row in q.question_items:
            for c in q.question_columns:
                for f in c.get("fields") or [None]:
                    label = c["label"] or c["key"]
                    if f:
                        label += " / " + (f["label"] or f["key"])
                        write(fmt="number" if c["kind"] == "number" else "string")
                    else:
                        choose(c["options"], multi=c["kind"] == "checkbox")
                        if c["kind"] == "checkbox":
                            label += " (select all)"
                    if c.get("required"):
                        label += " *"
                    parts[-1].update(
                        row=row,
                        key=c["key"],
                        subkey=f["key"] if f else None,
                        label=label,
                    )
    elif k in {"linear_scale", "likert_five"} and layout == "x":
        options = list(q.question_options)
        if len(options) < 2:
            raise ValueError("A line needs at least two ratings.")
        hint = "Draw one X on the line. The nearest rating counts."
        choose(options)
        parts[-1].update(slider=True, x_scale=True)
    elif (k == "numerical" and settings.get("type") == "slider") or (
        k == "numerical_range" and settings
    ):
        axis = _axis(settings)
        ticks = (
            _ticks(axis)
            if layout == "bubbles"
            else [axis_value(axis, i) for i in (0, axis["intervals"])]
        )
        for bound, outside in (
            (getattr(q, "min_value", None), lambda b: ticks[0] < b),
            (getattr(q, "max_value", None), lambda b: ticks[-1] > b),
        ):
            if (
                isinstance(bound, (int, float))
                and not getattr(q, "permissive", False)
                and outside(bound)
            ):
                raise ValueError(
                    f"Slider positions exceed the allowed range for {name}."
                )
        hint = (
            "Fill one circle across the entire scale."
            if k == "numerical"
            else "Fill one circle for each endpoint."
        )
        if layout != "bubbles":
            line = "the line" if k == "numerical" else "each line"
            hint = f"Draw one X on {line}. Center it at your answer."
            if layout == "bracket":
                hint = "Draw a bracket as shown. Use an X for one value."
            if axis["step"] != 1:
                hint += f" Step size {axis['step']:g}."
        for key in [None] if k == "numerical" else ["min", "max"]:
            label = {"min": "Minimum", "max": "Maximum", None: ""}[key]
            if layout == "bubbles":
                choose(ticks, label, key)
            else:
                write(label, key, "number")
                parts[-1].update(axis=axis, x_scale=True)
                if layout == "bracket":
                    parts[-1]["bracket"] = True
            parts[-1]["slider"] = True
    elif k == "survey_message":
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
            if layout == "boxes":
                hint = f"Write ranks 1 to {q.num_selections} once each. Leave unranked items blank."
                write(str(option), str(option), "integer")
                parts[-1].update(
                    cells=[len(str(q.num_selections))], ranks=q.num_selections
                )
            else:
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
        if k == "date" and layout != "lines":
            parts[0].update(cells=[4, 2, 2], format="date")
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
        if k in {"email", "url"} and layout != "lines":
            hint += " One character per box, including punctuation."
            parts[0].update(
                cells=True, format="characters", lines=settings.get("writing_lines", 2)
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
    elif k == "distribution" and layout == "histogram":
        hint = "Fill one circle per column for its percentage. Include zeros. Total must be 100%."
        for key in q.answer_keys:
            choose(range(100, -1, -10), str(key), str(key))
            parts[-1]["histogram"] = True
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
            if k == "budget" and layout != "lines":
                parts[-1].update(cells=[max(6, len(str(q.budget_sum)) + 3)])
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
        if k in {"numerical", "numerical_range", "date", "date_time"} and not parts[
            0
        ].get("slider"):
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


def _ranks(part):
    return part["options"] or list(range(1, part["ranks"] + 1))


def _side_values(parts, answer):
    if not isinstance(answer, dict) or answer.keys() - {p["row"] for p in parts}:
        raise ValueError("Check table rows.")
    for row in answer.values():
        if not isinstance(row, dict) or row.keys() - {p["key"] for p in parts}:
            raise ValueError("Check table columns.")
    values = []
    for p in parts:
        value = answer.get(p["row"], {}).get(p["key"])
        if value is not None and p["subkey"]:
            if not isinstance(value, dict) or value.keys() - {
                a["subkey"] for a in parts if a["key"] == p["key"]
            }:
                raise ValueError("Check table fields.")
            value = value.get(p["subkey"])
            if value is not None:
                value = str(value)
        values.append(value)
    return values


def split_answer(field, answer):
    """Map a logical synthetic response to the ordered parts of a fillable proof."""
    parts, k = field["parts"], field["kind"]
    if answer is None:
        return [None] * len(parts)
    if k == "survey_message":
        if answer != "continued":
            raise ValueError("Messages take no answer.")
        return []
    if k == "free_text":
        return [answer]
    if k == "side_by_side":
        return _side_values(parts, answer)
    if k == "drawing":
        if not isinstance(answer, dict) or not answer.get("strokes"):
            raise ValueError("Supply drawing strokes.")
        strokes = answer["strokes"]
        if any(s.get("line") not in {p["key"] for p in parts} for s in strokes):
            raise ValueError("Unknown drawing line.")
        return [
            json.dumps({"strokes": [s for s in strokes if s.get("line") == p["key"]]})
            for p in parts
        ]
    if k == "rank":
        if isinstance(answer, list):
            if len(set(answer)) != len(answer):
                raise ValueError("Duplicate ranked choice.")
            answer = {str(o): i + 1 for i, o in enumerate(answer)}
        if not isinstance(answer, dict) or sorted(answer.values()) != _ranks(parts[0]):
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
    if k in {"numerical", "linear_scale", "likert_five"} and parts[0].get("slider"):
        return [answer]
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
        if v is not None and p.get("histogram"):
            percentage = Fraction(str(v)) * 100
            if percentage not in p["options"]:
                raise ValueError("Histogram percentages must be multiples of ten.")
            v = int(percentage)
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
    if part.get("axis"):
        return axis_value(part["axis"], axis_index(part["axis"], value))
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
    if fmt == "date" and isinstance(value, str) and re.fullmatch(r"[0-9]{8}", value):
        return f"{value[:4]}-{value[4:6]}-{value[6:]}"
    if fmt in {"characters", "phone", "date"} and "[unclear]" in str(value):
        raise ValueError("Resolve each unclear character before accepting.")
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
    if k == "drawing":
        strokes = []
        for p, raw in zip(parts, data):
            if raw is None:
                continue
            value = json.loads(raw)
            if (
                not isinstance(value, dict)
                or set(value) != {"strokes"}
                or not isinstance(value["strokes"], list)
            ):
                raise ValueError("Supply an object containing drawing strokes.")
            for stroke in value["strokes"]:
                if (
                    not isinstance(stroke, dict)
                    or stroke.get("line", p["key"]) != p["key"]
                ):
                    raise ValueError("Check drawing line names.")
                if p["key"] is not None:
                    stroke["line"] = p["key"]
                strokes.append(stroke)
        return {"strokes": strokes}
    if k == "side_by_side":
        table = {}
        for p, v in zip(parts, data):
            if v is None:
                continue
            row = table.setdefault(p["row"], {})
            if p["subkey"]:
                row.setdefault(p["key"], {})[p["subkey"]] = v
            else:
                row[p["key"]] = v
        return table
    if k == "free_text" or (
        k in {"numerical", "linear_scale", "likert_five"} and parts[0].get("slider")
    ):
        return data[0]
    if k == "rank":
        pairs = [(v, p["key"]) for p, v in zip(parts, data) if v is not None]
        if sorted(v for v, _ in pairs) != _ranks(parts[0]):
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
    if k == "numerical_range" and parts[0].get("bracket") and data[0] > data[1]:
        raise ValueError("The lower endpoint cannot exceed the upper endpoint.")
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
