"""Local edits to individual items in the three lists used to build a job."""

import json
import shlex

import click

from .local_edit import LocalEditCommand

from edsl.cli_shared import (
    EXIT_NOT_FOUND,
    EXIT_USAGE,
    EXIT_VALIDATION,
    error,
    load_any_object,
    load_json_object,
    output,
    raw_output_written,
    save_edsl_object,
)


def named_agent_index(agents, name):
    """Resolve a printed name without dropping leading zeros or choosing between duplicates."""
    matches = [
        index for index, agent in enumerate(agents)
        if agent.name is not None and str(agent.name) == name
    ]
    if not matches:
        error("AGENT_NOT_FOUND", f"No agent has the exact name {name!r}.",
              suggestion="Check the saved agent name, including case and leading zeros.", exit_code=EXIT_NOT_FOUND)
    if len(matches) > 1:
        error("AMBIGUOUS_AGENT_NAME", f"{len(matches)} agents have the printed name {name!r}.",
              suggestion="Inspect the matching positions and use --index to choose one.",
              details=[{"name": name, "indices": matches}], exit_code=EXIT_VALIDATION)
    return matches[0]


def register(group, object_type):
    patch_help = (
        "JSON object or file. Change only the supplied fields, merging nested objects."
    )
    if object_type == "AgentList":
        patch_help += (
            ' Put agent traits under "traits", e.g. {"traits":{"region":"North"}}.'
            " Returns the previous and saved values for supplied fields."
        )

    @group.command("edit-item", cls=LocalEditCommand if object_type == "AgentList" else click.Command)
    @click.argument("path", type=click.Path(exists=True, dir_okay=False))
    @click.option(
        "--index",
        type=click.IntRange(min=0),
        help="Zero-based item position. Defaults to the end for --insert.",
    )
    @click.option(
        "--patch",
        help=patch_help,
    )
    @click.option("--insert", help="Insert an item from a JSON object or file.")
    @click.option("--remove", is_flag=True, help="Remove the selected item.")
    @click.option(
        "--output",
        "-o",
        "output_path",
        type=click.Path(dir_okay=False),
        help="Write a separate file. Defaults to the input.",
    )
    def edit_item(path, index, patch, insert, remove, output_path, name=None):
        """Insert, update, or remove one item in a local package."""
        if sum((patch is not None, insert is not None, remove)) != 1:
            error(
                "USAGE_ERROR",
                "Choose one of --patch, --insert, or --remove.",
                exit_code=EXIT_USAGE,
            )
        if name is not None and (index is not None or insert is not None):
            error("USAGE_ERROR", "Use --name by itself to identify an existing agent for a patch or removal.", exit_code=EXIT_USAGE)
        if index is None and insert is None and name is None:
            error(
                "USAGE_ERROR",
                "Specify --name or --index for the agent." if object_type == "AgentList" else "--index is required when updating or removing an item.",
                exit_code=EXIT_USAGE,
            )
        try:
            items = load_any_object(path, preview=True)
            if type(items).__name__ != object_type:
                raise ValueError(f"Expected {object_type}, got {type(items).__name__}.")
            if name is not None:
                index = named_agent_index(items, name)
            if index is None:
                index = len(items)
            last_index = len(items) if insert is not None else len(items) - 1
            if index > last_index:
                raise ValueError(
                    f"Index {index} is out of bounds for {len(items)} items."
                )
            if remove:
                del items[index]
            else:
                fields = load_json_object(insert if insert is not None else patch)
                original = (
                    {}
                    if insert is not None
                    else items[index].to_dict(add_edsl_version=False)
                )
                item, recorded = patched_item(object_type, original, fields)
                if insert is not None:
                    items.insert(index, item)
                else:
                    items[index] = item
            saved = save_edsl_object(items, output_path or path, sync_coop=False)
            if not raw_output_written(saved):
                receipt = {
                    "object_type": object_type,
                    "index": index,
                    "item_count": len(items),
                    "saved": saved,
                }
                if object_type == "AgentList" and patch is not None:
                    receipt["patch"] = {
                        "before": requested_fields(original, fields),
                        "after": requested_fields(recorded, fields),
                    }
                output(receipt)
        except Exception as exc:
            error("VALIDATION_ERROR", str(exc), exit_code=EXIT_VALIDATION)

    if object_type == "AgentList":
        edit_item.params.append(
            click.Option(["--name"], help="Patch or remove the agent with this exact, unique saved name.")
        )


def patched_item(object_type, original, fields, *, option="--patch"):
    merged = _merge_fields(original, fields)
    item = _item_from_dict(object_type, merged.copy())
    # Some native deserializers silently ignore unrecognized fields.
    recorded = item.to_dict(add_edsl_version=False)
    if _merge_fields(recorded, fields) != recorded:
        if object_type == "AgentList" and original:
            _explain_misplaced_traits(original, recorded, fields, option)
        raise ValueError(f"The supplied fields cannot be stored on this {object_type} item.")
    return item, recorded


def _explain_misplaced_traits(original, recorded, fields, option):
    misplaced = fields.keys() - recorded.keys()
    if not misplaced or not misplaced.issubset(original["traits"]):
        return

    nested = fields.get("traits", {})
    if not isinstance(nested, dict) or misplaced.intersection(nested):
        return

    corrected = {key: value for key, value in fields.items() if key not in misplaced}
    corrected["traits"] = {**nested, **{key: fields[key] for key in sorted(misplaced)}}
    argument = shlex.quote(json.dumps(corrected, ensure_ascii=False))
    error(
        "VALIDATION_ERROR",
        f"Put the following agent traits under 'traits': {', '.join(sorted(misplaced))}.",
        suggestion=f"Use {option} {argument}",
        exit_code=EXIT_VALIDATION,
    )


def requested_fields(data, patch):
    """Project the saved record onto the patch, preserving absent versus null."""
    selected = {}
    for key, requested in patch.items():
        if key in data:
            value = data[key]
            if isinstance(value, dict) and isinstance(requested, dict):
                value = requested_fields(value, requested)
            selected[key] = value
    return selected


def _merge_fields(original, patch):
    result = original.copy()
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            value = _merge_fields(result[key], value)
        result[key] = value
    return result


def _item_from_dict(object_type, data):
    if object_type == "AgentList":
        from edsl import Agent

        return Agent.from_dict(data)
    if object_type == "ScenarioList":
        from edsl import Scenario

        return Scenario.from_dict(data)
    from edsl.language_models.model_list_serializer import model_from_dict

    return model_from_dict(data)
