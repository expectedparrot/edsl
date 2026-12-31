"""Bounded, data-only expansion of local CLI command recipes.

This is construction-time repetition, not a runtime loop or a template engine.
It neither evaluates Python/Jinja nor reads environment variables or files.
"""

import json
import re

MAX_EXPANSION = 100_000
MAX_DEPTH = 16
NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
TOKEN = re.compile(r"@@\{|@\{([^{}]+)\}")


def definitions(entries):
    result = {}
    for entry in entries:
        name, separator, raw = entry.partition("=")
        if not separator or not NAME.fullmatch(name) or name in result:
            raise ValueError("Use distinct --define NAME=JSON bindings")
        try:
            value = json.loads(raw)
            json.dumps(value, allow_nan=False)
        except (ValueError, TypeError) as exc:
            raise ValueError(f"Binding {name!r} must contain finite JSON data") from exc
        result[name] = value
    return result


def lookup(name, scope):
    if not isinstance(name, str) or not name:
        raise ValueError("Construction binding paths must be nonempty strings")
    value = scope
    for part in name.split("."):
        if not isinstance(value, dict) or part not in value:
            raise ValueError(f"Unknown construction binding: {name}")
        value = value[part]
    return value


def interpolate(text, scope):
    if not scope:
        return text  # Preserve legacy literal command arrays without bindings.

    def replace(match):
        if match.group(0) == "@@{":
            return "@{"
        value = lookup(match.group(1), scope)
        return value if isinstance(value, str) else json.dumps(value, allow_nan=False)

    # A single pass: binding contents are literal, including other placeholders.
    return TOKEN.sub(replace, text)


def expand(nodes, scope=None):
    """Yield (argv, source description); check all selected commands before writes."""
    visited = 0

    def walk(items, bindings, path, depth):
        nonlocal visited
        if depth > MAX_DEPTH:
            raise ValueError(f"{path}: construction nesting exceeds {MAX_DEPTH}")
        if not isinstance(items, list) or not items:
            raise ValueError(f"{path}: commands must be a nonempty list")
        for index, node in enumerate(items, 1):
            visited += 1
            if visited > MAX_EXPANSION:
                raise ValueError(
                    f"Construction expansion exceeds {MAX_EXPANSION} entries"
                )
            source = f"{path} / entry {index}"
            if isinstance(node, list):
                if not node or any(type(v) is not str for v in node):
                    raise ValueError(f"{source}: use an array of CLI argument strings")
                try:
                    yield [interpolate(v, bindings) for v in node], source
                except ValueError as exc:
                    raise ValueError(f"{source}: {exc}") from exc
            elif isinstance(node, dict) and set(node) == {"repeat", "over", "commands"}:
                name, values = node["repeat"], node["over"]
                if (
                    not isinstance(name, str)
                    or not NAME.fullmatch(name)
                    or name in bindings
                ):
                    raise ValueError(
                        f"{source}: repeat needs a new, unshadowed binding name"
                    )
                if isinstance(values, dict) and set(values) == {"range"}:
                    bounds = values["range"]
                    if (
                        not isinstance(bounds, list)
                        or len(bounds) != 2
                        or any(type(v) is not int for v in bounds)
                    ):
                        raise ValueError(
                            f"{source}: range requires two integer bounds [start, stop)"
                        )
                    if not 1 <= bounds[1] - bounds[0] <= MAX_EXPANSION:
                        raise ValueError(
                            f"{source}: range must contain 1 through {MAX_EXPANSION} entries"
                        )
                    values = range(*bounds)
                elif isinstance(values, dict) and set(values) == {"binding"}:
                    values = lookup(values["binding"], bindings)
                if (
                    not isinstance(values, (list, range))
                    or not 1 <= len(values) <= MAX_EXPANSION
                ):
                    raise ValueError(
                        f"{source}: repeat over a nonempty bounded list or range"
                    )
                for position, value in enumerate(values):
                    local = dict(bindings)
                    local[name] = {
                        "value": value,
                        "index": position + 1,
                        "previous": values[position - 1] if position else None,
                        "first": position == 0,
                        "last": position == len(values) - 1,
                    }
                    yield from walk(
                        node["commands"],
                        local,
                        f"{source} / {name}[{position + 1}]",
                        depth + 1,
                    )
            elif isinstance(node, dict) and set(node) in (
                {"if", "then"},
                {"if", "then", "else"},
            ):
                if not isinstance(node["if"], str):
                    raise ValueError(
                        f"{source}: if must name a Boolean construction binding"
                    )
                condition = lookup(node["if"], bindings)
                if type(condition) is not bool:
                    raise ValueError(f"{source}: if binding must be Boolean")
                for branch in ("then", "else"):
                    if branch in node and (
                        not isinstance(node[branch], list) or not node[branch]
                    ):
                        raise ValueError(
                            f"{source}: {branch} must be a nonempty command list"
                        )
                selected = "then" if condition else "else"
                if selected in node:
                    yield from walk(
                        node[selected], bindings, source + " / " + selected, depth + 1
                    )
            else:
                raise ValueError(
                    f"{source}: use an argument array, repeat/over/commands, or if/then/else"
                )

    yield from walk(nodes, dict(scope or {}), "command file", 0)
