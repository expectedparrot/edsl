"""Package hosted run evidence without converting it into synthetic interviews."""

import json
import shutil
from collections import Counter
from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory

from filelock import FileLock

from edsl.workflows.hosted import identifier


def validate_run_record(record, run_id):
    """Validate the saved format, definition fingerprint and item counts."""
    from edsl._data_contracts import definition_fingerprint
    from edsl.workflows.experiment import WorkflowExperiment

    if (
        not isinstance(record, dict)
        or record.get("type") != "hosted_experiment_run"
        or type(record.get("version")) is not int
        or record["version"] != 1
        or record.get("id") != identifier(run_id)
        or not isinstance(record.get("items"), list)
        or not isinstance(record.get("events"), list)
        or not isinstance(record.get("executions"), list)
    ):
        raise ValueError("Expected a version 1 hosted export for the requested run")
    experiment = WorkflowExperiment.from_dict(record["definition"])
    if definition_fingerprint(record["definition"]) != record["definition_hash"]:
        raise ValueError("Export definition does not match its recorded fingerprint")
    counts = Counter(item["status"] for item in record["items"])
    if dict(counts) != record["counts"]:
        raise ValueError("Export counts do not match its work items")
    return experiment


def run_file_tree(record, run_id):
    """Retain the complete export and add a protocol walkthrough and file index."""
    from edsl import FileTree
    from edsl.workflows.explain import render_html
    from edsl.workflows.hosted_review import render_run_html

    experiment = validate_run_record(record, run_id)
    counts = Counter(item["status"] for item in record["items"])

    def cell(value):
        return escape(str(value)).replace("|", "&#124;").replace("\n", " ")

    statuses = "\n".join(
        f"| {cell(status)} | {count} |" for status, count in sorted(counts.items())
    )
    readme = f"""# Experiment run {identifier(run_id)}

Saved run status: <code>{cell(record["status"])}</code>.
{len(experiment.agents)} participants; {len(experiment.workflow.steps)} defined steps;
{len(record["items"])} work items; {len(record["executions"])} execution records.

| Work-item status | Count |
| --- | ---: |
{statuses}

## Files

| File | Contents |
| --- | --- |
| [run.json](run.json) | Complete server export: accepted answers, frozen forms, observations, executions, rejected late responses, state events, interventions, and timer evidence. |
| [definition.json](definition.json) | The saved experiment rules, participants, and execution plan, copied from the export. |
| [presentation.json](presentation.json) | Saved presentation sidecar; `null` if none was configured. |
| [run.html](run.html) | Offline assignment matrix with dependencies, accepted answers, observations, executions, journals, and interventions. |
| [protocol.html](protocol.html) | Offline flow diagram and expandable explanation of the saved protocol. This describes the design, not the realized path or outcomes. |

## Using the evidence

In `run.json`, `items[].answers` are accepted answers. Keep `items[].status` and
`response_source` when analyzing them: timeout defaults are not participant
choices, and blocked or skipped items are not observed decisions. Execution
responses can include failed or rejected attempts; do not count them as accepted
choices. Frozen forms and recorded observations retain the available information;
freezing a form alone is not proof that a person viewed it.

To analyze compatible steps with the Results CLI, project this saved export:

```sh
ep orchestration hosted results --file run.json --step 'STEP_PATTERN' --output choices.ep
```

Replace `STEP_PATTERN` with a step name or quoted glob from the protocol diagram.
The Results retain all selected assignments and label human, worker, scripted,
timeout and unanswered sources. Fixed scripted replies and timeout defaults are
not participant choices; filter explicitly when counting choices.

This is a snapshot and may describe an unfinished run. No model calls are made
to produce this index or walkthrough. This FileTree is an evidence
bundle, not an EDSL Results object. It can be inspected, materialized, versioned,
and shared through the ordinary FileTree commands.
"""

    def encoded(value):
        return json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n"

    contents = {
        "README.md": readme,
        "run.json": encoded(record),
        "definition.json": encoded(record["definition"]),
        "presentation.json": encoded(record.get("presentation")),
        "run.html": render_run_html(record),
        "protocol.html": render_html(experiment),
    }
    admission = record.get("admission")
    if admission:
        children = record.get("practice_runs", [])
        assigned = admission["participants"]
        expected = [s["practice_run_id"] for s in assigned]
        actual = [c["id"] for c in children]
        if len(set(actual)) != len(actual) or sorted(actual) != sorted(expected):
            raise ValueError("Practice exports do not match the admission assignments")
        rows = []
        by_id = {s["practice_run_id"]: s for s in assigned}
        for child in children:
            child_id = identifier(child["id"])
            child_experiment = validate_run_record(child, child_id)
            if child.get("admission") or child.get("practice_runs"):
                raise ValueError("Nested practice admission is not supported")
            directory = f"practice/{child_id}"
            contents[f"{directory}/run.json"] = encoded(child)
            contents[f"{directory}/run.html"] = render_run_html(child)
            contents[f"{directory}/protocol.html"] = render_html(child_experiment)
            seat = by_id[child_id]
            rows.append(
                f"| {cell(seat['participant_id'])} | {cell(seat.get('completed_at') or 'Pending')} | "
                f"[Review]({directory}/run.html) · [JSON]({directory}/run.json) · [Protocol]({directory}/protocol.html) |"
            )
        contents["README.md"] += (
            "\n## Required practice\n\n"
            "Each human has an isolated practice run. The main experiment waits for every "
            "learner to complete all declared assignments. These transcripts record practice "
            "answers and state changes separately from main-game outcomes.\n\n"
            "| Participant | Completed at | Evidence |\n| --- | --- | --- |\n"
            + "\n".join(rows)
            + "\n"
        )
    return FileTree(contents)


def save_run_file_tree(record, run_id, path):
    """Write a new private package atomically; leave existing snapshots intact."""
    path = Path(path)
    if path.suffix != ".ep":
        raise ValueError("Use an .ep output path for a FileTree export")
    tree = run_file_tree(record, run_id)
    save_snapshot(tree, path, message=f"Hosted run {identifier(run_id)}")
    return {
        "id": identifier(run_id),
        "status": record["status"],
        "path": str(path),
        "object_type": "FileTree",
        "files": list(tree),
        "model_calls": 0,
    }


def save_snapshot(obj, path, *, message):
    """Save a new private native package without publishing or overwriting it."""
    from edsl.cli_shared import private_output

    path = Path(path)
    if path.suffix != ".ep":
        raise ValueError("Use an .ep output path for a native package")
    path.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(str(path.with_name(f".{path.name}.lock")), timeout=0):
        if path.exists() or path.is_symlink():
            raise ValueError(
                f"Choose a new {type(obj).__name__} output path for this snapshot"
            )
        with TemporaryDirectory(prefix="edsl-hosted-export-") as directory:
            package = Path(directory) / "run.ep"
            obj.git.save(package, message=message, sync_coop=False)
            with private_output(path) as temporary:
                shutil.copyfile(package, temporary)
