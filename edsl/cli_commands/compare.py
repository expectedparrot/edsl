"""Compare the complete reopened JSON definitions of local EDSL objects."""

import json
from itertools import zip_longest
from pathlib import Path

import click

from edsl.cli_shared import (
    EXIT_VALIDATION,
    error,
    load_git_object,
    load_openable_json,
    output,
)


_MISSING = object()


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Two keys serialize to the same JSON name: {key!r}")
        result[key] = value
    return result


def _read_definition(path):
    try:
        source = Path(path)
        if source.suffix == ".ep":
            obj = load_git_object(source, sync_coop=False)
        else:
            obj = load_openable_json(source, preview=True)
        serialized = json.dumps(obj.to_dict(), allow_nan=False)
        return type(obj).__name__, json.loads(
            serialized, object_pairs_hook=_unique_keys
        )
    except Exception as exc:
        error(
            "COMPARE_INPUT_ERROR",
            f"Could not read the EDSL definition from {path}: {exc}",
            suggestion="Inspect that file with ep inspect.",
            exit_code=EXIT_VALIDATION,
        )


def _preview(value):
    if isinstance(value, (dict, list)):
        return {
            "type": "object" if isinstance(value, dict) else "array",
            "length": len(value),
        }
    if isinstance(value, str) and len(value) > 240:
        return {"type": "string", "length": len(value), "preview": value[:240]}
    return value


def _differences(before, after, path=()):
    if isinstance(before, dict) and isinstance(after, dict):
        for key in sorted(before.keys() | after.keys()):
            yield from _differences(
                before.get(key, _MISSING), after.get(key, _MISSING), (*path, key)
            )
    elif isinstance(before, list) and isinstance(after, list):
        for index, (old, new) in enumerate(
            zip_longest(before, after, fillvalue=_MISSING)
        ):
            yield from _differences(old, new, (*path, index))
    elif type(before) is not type(after) or before != after:
        change = {"path": path}
        if before is not _MISSING:
            change["before"] = _preview(before)
        if after is not _MISSING:
            change["after"] = _preview(after)
        yield change


def _agent_names(path, before, after):
    if len(path) < 2 or path[0] != "agent_list" or not isinstance(path[1], int):
        return {}
    index = path[1]
    names = {}
    for side, definition in (("reference", before), ("candidate", after)):
        rows = definition["agent_list"]
        if index < len(rows) and rows[index].get("name") is not None:
            names[side] = _preview(rows[index]["name"])
    return {"agent_names": names} if names else {}


@click.command(
    short_help="Compare complete saved EDSL definitions, including entry order and settings."
)
@click.argument("reference", type=click.Path(exists=True, dir_okay=False))
@click.argument(
    "candidates", nargs=-1, required=True, type=click.Path(exists=True, dir_okay=False)
)
@click.option(
    "--max-differences",
    type=click.IntRange(min=0),
    default=20,
    show_default=True,
    help="Maximum differences to display per candidate. Zero returns counts only.",
)
@click.option(
    "--require-match",
    is_flag=True,
    help="Exit with a validation error if any candidate differs.",
)
def compare(reference, candidates, max_differences, require_match):
    """Check one or more local files against a reference without running or syncing them.

    Paths in the report use field names and zero-based list positions. Added or removed
    subtrees count once. Lists are compared in order. A missing field is distinct
    from a field whose value is null. The comparison uses each object's standard
    JSON export. Git history and optional runtime diagnostics are outside its scope.
    """
    reference_type, before = _read_definition(reference)
    comparisons = []
    for candidate in candidates:
        candidate_type, after = _read_definition(candidate)
        count = 0
        examples = []
        if candidate_type != reference_type:
            count = 1
            if max_differences:
                examples.append(
                    {
                        "path": [],
                        "before_type": reference_type,
                        "after_type": candidate_type,
                    }
                )
        else:
            for count, change in enumerate(_differences(before, after), start=1):
                if count <= max_differences:
                    if reference_type == "AgentList":
                        change.update(_agent_names(change["path"], before, after))
                    examples.append(change)
        comparisons.append(
            {
                "path": candidate,
                "object_type": candidate_type,
                "matches": count == 0,
                "difference_count": count,
                "differences": examples,
                "truncated": count > len(examples),
            }
        )
    matches = all(item["matches"] for item in comparisons)
    report = {
        "reference": reference,
        "reference_type": reference_type,
        "all_match": matches,
        "comparisons": comparisons,
    }
    if require_match and not matches:
        error(
            "DEFINITION_MISMATCH",
            "One or more saved definitions differ from the reference.",
            suggestion="Read comparisons for the candidate paths and changed fields.",
            details=[report],
            exit_code=EXIT_VALIDATION,
        )
    output(report)
