"""Append matched copies of one saved persona to a local panel."""

import click

from edsl.cli_shared import (
    EXIT_USAGE, EXIT_VALIDATION, error, load_any_object, load_json_object,
    output, raw_output_written, save_edsl_object,
)
from .list_edits import named_agent_index, patched_item, requested_fields
from .local_edit import LocalEditCommand


@click.command("variants", cls=LocalEditCommand)
@click.argument("path", type=click.Path(exists=True, dir_okay=False))
@click.option("--name", help="Exact saved name of the source respondent.")
@click.option("--index", type=click.IntRange(min=0), help="Zero-based source position.")
@click.option("--variant", "specs", required=True, multiple=True,
              help='JSON object or file with a new name and optional changes, e.g. {"name":"night","traits":{"shift":"night"}}. Repeat for more copies.')
@click.option("--output", "-o", "output_path", type=click.Path(dir_okay=False),
              help="Write the expanded panel to this path. Defaults to the input.")
def variants(path, name, index, specs, output_path):
    """Append named variations of one persona, retaining its other saved settings.

    Each variation starts from the same source. The receipt lists each new name, index, and before/after values for its patch.
    """
    if (name is None) == (index is None):
        error("USAGE_ERROR", "Choose one source respondent with --name or --index.", exit_code=EXIT_USAGE)
    from edsl import AgentList

    try:
        agents = load_any_object(path, preview=True)
        if not isinstance(agents, AgentList):
            raise ValueError(f"Expected AgentList, got {type(agents).__name__}.")
        if name is not None:
            index = named_agent_index(agents, name)
        if index >= len(agents):
            raise ValueError(f"Index {index} is out of bounds for {len(agents)} agents.")
        source = agents[index].to_dict(add_edsl_version=False)
        used = {str(a.name) for a in agents if a.name is not None}
        added = []
        for spec in specs:
            fields = load_json_object(spec)
            new_name = fields.get("name")
            if not isinstance(new_name, str) or not new_name.strip():
                raise ValueError("Each --variant needs a nonblank string name.")
            if new_name in used:
                raise ValueError(f"Respondent name {new_name!r} is already in the panel or another variant.")
            agent, recorded = patched_item("AgentList", source, fields, option="--variant")
            changed = {key: value for key, value in fields.items() if key != "name"}
            added.append({
                "name": new_name,
                "index": len(agents),
                "patch": {
                    "before": requested_fields(source, changed),
                    "after": requested_fields(recorded, changed),
                },
            })
            agents.append(agent)
            used.add(new_name)
        # List-level metadata is reapplied to every agent on package load.
        # Keep it only while it still describes the entire expanded panel.
        for field in ("codebook", "traits_presentation_template"):
            shared = getattr(agents, "_" + field)
            if shared is not None and any(getattr(agent, field) != shared for agent in agents):
                setattr(agents, "_" + field, None)
        saved = save_edsl_object(agents, output_path or path, sync_coop=False)
        if not raw_output_written(saved):
            output({"source": {"index": index, "name": agents[index].name}, "added": added,
                    "item_count": len(agents), "saved": saved})
    except Exception as exc:
        error("VALIDATION_ERROR", str(exc), exit_code=EXIT_VALIDATION)
