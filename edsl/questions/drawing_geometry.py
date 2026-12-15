"""The data-space contract shared by drawing questions and their responses."""

import math
import re

from .question_base_gen_mixin import TemplateRenderer

DASHES = {"solid": "", "dashed": "10 6", "dotted": "1 6", "dash-dot": "10 5 1 5"}
COLOR = r"^#[0-9a-fA-F]{6}$"
MAX_WIDTH = 20
MAX_STROKES = 1000
MAX_POINTS = 100000
STYLE_FIELDS = {"style", "width", "color"}


def _number(value):
    return type(value) in (int, float) and -math.inf < value < math.inf


def _fields(value, allowed, path):
    if not isinstance(value, dict):
        raise ValueError(f"{path} must be an object")
    for key in value:
        if key not in allowed:
            raise ValueError(f"{path}.{key} is not allowed")


def _style(item, path):
    if "style" in item and item["style"] not in tuple(DASHES):
        raise ValueError(f"{path}.style must be one of {list(DASHES)}")
    color = item.get("color", "#000000")
    if not isinstance(color, str) or not re.fullmatch(COLOR, color):
        raise ValueError(f"{path}.color must be #RRGGBB")
    width = item.get("width", 2)
    if not _number(width) or not 0 < width <= MAX_WIDTH:
        raise ValueError(f"{path}.width must be a number in (0, {MAX_WIDTH}]")


def _points(points, path, ranges, *, named, template=False):
    if template and TemplateRenderer.has_jinja_syntax(points):
        return
    if not isinstance(points, list) or not points:
        raise ValueError(f"{path} must be a nonempty array")
    for index, pair in enumerate(points):
        if not isinstance(pair, list) or len(pair) != 2:
            raise ValueError(f"{path}[{index}] must be an [x, y] pair")
        for dim, (value, bounds) in enumerate(zip(pair, ranges)):
            if template and TemplateRenderer.has_jinja_syntax(value):
                continue
            if not _number(value) or (
                bounds is not None and not bounds[0] <= value <= bounds[1]
            ):
                raise ValueError(
                    f"{path}[{index}][{dim}] is {value!r}, expected {'xy'[dim]} "
                    f"in {bounds} as a finite number"
                )
    if named and all(pair == points[0] for pair in points):
        raise ValueError(f"{path} requires at least two distinct points")


def validate_definition(q):
    if q.background not in ("blank", "grid", "cartesian"):
        raise ValueError("background must be blank, grid or cartesian")
    ranges = []
    for axis in "xy":
        bounds = getattr(q, axis + "_range")
        if not isinstance(getattr(q, axis + "_label"), str):
            raise ValueError(f"{axis}_label must be text")
        if TemplateRenderer.has_jinja_syntax(bounds):
            ranges.append(None)
            continue
        if (
            not isinstance(bounds, list)
            or len(bounds) != 2
            or not all(
                _number(n) or TemplateRenderer.has_jinja_syntax(n) for n in bounds
            )
        ):
            raise ValueError(f"{axis}_range requires two finite numbers")
        if all(map(_number, bounds)):
            if bounds[0] >= bounds[1]:
                raise ValueError(f"{axis}_range must be strictly increasing")
            ranges.append(bounds)
        else:
            ranges.append(None)
    for key, limit in (("max_strokes", MAX_STROKES), ("max_points", MAX_POINTS)):
        value = getattr(q, key)
        if type(value) is not int or not 1 <= value <= limit:
            raise ValueError(f"{key} must be an integer in [1, {limit}]")
    if q.lines is not None and (not isinstance(q.lines, list) or not q.lines):
        raise ValueError("lines must be a nonempty list or omitted for free drawing")
    if not isinstance(q.initial_lines, list):
        raise ValueError("initial_lines must be a list")
    names = set()
    for layer, items in (("lines", q.lines or []), ("initial_lines", q.initial_lines)):
        locked = layer == "initial_lines"
        allowed = (
            STYLE_FIELDS
            | {"name", "label"}
            | ({"points", "editable"} if locked else {"required"})
        )
        for i, item in enumerate(items):
            path = f"{layer}[{i}]"
            _fields(item, allowed, path)
            name = item.get("name")
            if not isinstance(name, str) or not name.strip() or name in names:
                raise ValueError(f"{path}.name must be unique, nonempty text")
            names.add(name)
            if (
                not isinstance(item.get("label", name), str)
                or not item.get("label", name).strip()
            ):
                raise ValueError(f"{path}.label must be nonempty text")
            _style(item, path)
            if locked:
                if item.get("editable", False) is not False:
                    raise ValueError(f"{path}.editable must be false")
                _points(
                    item.get("points"),
                    path + ".points",
                    ranges,
                    named=True,
                    template=True,
                )
            elif type(item.get("required", True)) is not bool:
                raise ValueError(f"{path}.required must be boolean")
    minimum = max(1, len(q.required_lines))
    if minimum > q.max_strokes or (q.lines and 2 * minimum > q.max_points):
        raise ValueError(
            "max_strokes or max_points cannot accommodate the required drawing"
        )


def validate_drawing(q, answer):
    if not all(
        isinstance(bounds, list) and all(map(_number, bounds))
        for bounds in (q.x_range, q.y_range)
    ):
        raise ValueError(
            "Resolve the drawing ranges with a scenario before checking answers"
        )
    _fields(answer, {"strokes"}, "answer")
    strokes = answer.get("strokes")
    if not isinstance(strokes, list) or not 1 <= len(strokes) <= q.max_strokes:
        raise ValueError(f"strokes must contain 1 to {q.max_strokes} strokes")
    names = [line["name"] for line in q.lines or []]
    missing = set(q.required_lines)
    total = 0
    for i, stroke in enumerate(strokes):
        path = f"strokes[{i}]"
        _fields(
            stroke, {"points", "line"} if names else {"points"} | STYLE_FIELDS, path
        )
        if names:
            name = stroke.get("line")
            if name not in names:
                raise ValueError(f"{path}.line is {name!r}, expected one of {names}")
            missing.discard(name)
        else:
            _style(stroke, path)
        points = stroke.get("points")
        if isinstance(points, list):
            total += len(points)
            if total > q.max_points:
                raise ValueError(f"{path}.points exceeds {q.max_points} total points")
        _points(points, path + ".points", (q.x_range, q.y_range), named=bool(names))
    if missing:
        raise ValueError(f"strokes missing required lines: {sorted(missing)}")


def answer_schema(q):
    """Describe structural constraints for ep surveys response-schema."""

    def coordinate(bounds):
        schema = {"type": "number"}
        if isinstance(bounds, list):
            for key, limit in zip(("minimum", "maximum"), bounds):
                if _number(limit):
                    schema[key] = limit
        return schema

    properties = {
        "points": {
            "type": "array",
            "minItems": 2 if q.lines else 1,
            "maxItems": q.max_points,
            "items": {
                "type": "array",
                "minItems": 2,
                "maxItems": 2,
                "prefixItems": [coordinate(q.x_range), coordinate(q.y_range)],
            },
        }
    }
    if q.lines:
        properties["line"] = {
            "type": "string",
            "enum": [line["name"] for line in q.lines],
        }
    else:
        properties.update(
            style={"type": "string", "enum": list(DASHES)},
            color={"type": "string", "pattern": COLOR},
            width={"type": "number", "exclusiveMinimum": 0, "maximum": MAX_WIDTH},
        )
    return {
        "required": ["strokes"],
        "additionalProperties": False,
        "properties": {
            "strokes": {
                "type": "array",
                "minItems": max(1, len(q.required_lines)),
                "maxItems": q.max_strokes,
                "items": {
                    "type": "object",
                    "properties": properties,
                    "additionalProperties": False,
                    "required": ["points", "line"] if q.lines else ["points"],
                },
            }
        },
    }
