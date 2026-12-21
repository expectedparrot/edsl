"""Authoring and local simulation commands for shared-state machines."""

from __future__ import annotations

import click

from edsl._data_contracts import canonical_data

from edsl.cli_shared import (
    EXIT_ERROR,
    EXIT_NOT_FOUND,
    EXIT_USAGE,
    EXIT_VALIDATION,
    error,
    load_results_object,
    output,
    read_json_file,
)


def _load_machine(path: str):
    return _load_source(path).machine


class _Source:
    """A machine read from Machine JSON, SharedStateMap JSON, or a .ep package."""

    def __init__(self, machine, state_map=None, commit=None):
        self.machine, self.state_map, self.commit = machine, state_map, commit

    def identity(self) -> dict:
        from edsl._data_contracts import definition_fingerprint

        data = {"machine": self.machine.name}
        if self.state_map is not None:
            data.update(
                state_id=self.state_map.state_id,
                description=self.state_map.description,
                machine_name=self.state_map.machine_name,
                definition_hash=definition_fingerprint(self.state_map.definition.to_dict()),
            )
        if self.commit is not None:
            data["commit"] = self.commit
        return data


def _load_source(path: str, ref: str | None = None) -> _Source:
    from pathlib import Path

    from edsl.sharedstate import Machine, SharedStateMap

    if path.endswith(".ep"):
        if not Path(path).exists():
            error("FILE_NOT_FOUND", f"File not found: {path}", exit_code=EXIT_NOT_FOUND)
        try:
            state_map = SharedStateMap.git.load(path, ref=ref or "HEAD", sync_coop=False)
        except Exception as exc:
            error(
                "VALIDATION_ERROR",
                f"Could not load a SharedStateMap from {path}"
                + (f" at {ref}" if ref else "")
                + f": {exc}",
                suggestion="Create one with 'ep state create --machine <machine.json> --state-id <id> --save <path>.ep'.",
                exit_code=EXIT_VALIDATION,
            )
        try:
            state_map.machine.validate()
        except Exception as exc:
            error("VALIDATION_ERROR", f"Invalid machine definition: {exc}", exit_code=EXIT_VALIDATION)
        return _Source(state_map.machine, state_map, state_map.git.commit)

    if ref is not None:
        error(
            "USAGE_ERROR",
            "--ref requires a .ep package.",
            suggestion="Pass a SharedStateMap .ep path, or drop --ref for a JSON file.",
            exit_code=EXIT_USAGE,
        )
    payload = read_json_file(path)
    try:
        if isinstance(payload, dict) and payload.get("type") == "shared_state_map":
            state_map = SharedStateMap.from_dict(payload)
            machine = state_map.machine
        else:
            state_map, machine = None, Machine.from_dict(payload)
        machine.validate()
        return _Source(machine, state_map)
    except Exception as exc:
        error(
            "VALIDATION_ERROR",
            f"Invalid machine definition: {exc}",
            suggestion="Check the serialized Machine format and run 'ep state validate --file <path>'.",
            exit_code=EXIT_VALIDATION,
        )


def _summary(machine) -> dict:
    data = machine.to_dict()
    return {
        "constants": data.get("constants", {}),
        "fields": data.get("fields", {}),
        "commands": data.get("commands", {}),
        "view": data.get("view", {}),
        "complete_when": data.get("complete_when"),
        "close_effects": data.get("close_effects", []),
        "algorithms": data.get("algorithms", []),
    }


def _diff_named(before: dict, after: dict) -> dict:
    return {
        "added": sorted(after.keys() - before.keys()),
        "removed": sorted(before.keys() - after.keys()),
        "changed": sorted(k for k in before.keys() & after.keys() if canonical_data(before[k]) != canonical_data(after[k])),
    }


def diff_sources(before: _Source, after: _Source) -> dict:
    """Summarize what changed between two shared-state definitions."""
    from edsl._data_contracts import definition_fingerprint

    old, new = _summary(before.machine), _summary(after.machine)
    sections = {
        name: _diff_named(old[name], new[name])
        for name in ("constants", "fields", "commands", "view")
    }
    field_details = {}
    for name in sections["fields"]["changed"]:
        a, b = old["fields"][name], new["fields"][name]
        field_details[name] = [key for key in sorted(a.keys() | b.keys()) if key not in a or key not in b or canonical_data(a[key]) != canonical_data(b[key])]
    other = [
        name
        for name in ("complete_when", "close_effects", "algorithms")
        if canonical_data(old[name]) != canonical_data(new[name])
    ]
    old_caps = set(before.machine.required_capabilities()["requires"])
    new_caps = set(after.machine.required_capabilities()["requires"])
    old_def = (before.state_map.definition.to_dict() if before.state_map else None)
    new_def = (after.state_map.definition.to_dict() if after.state_map else None)
    old_machine, new_machine = before.machine.to_dict(), after.machine.to_dict()
    definition_changed = (
        canonical_data(old_def) != canonical_data(new_def) if old_def is not None and new_def is not None
        else canonical_data(old_machine) != canonical_data(new_machine)
    )
    metadata = {}
    if before.state_map is not None and after.state_map is not None:
        for key in ("state_id", "description", "machine_name"):
            a, b = getattr(before.state_map, key), getattr(after.state_map, key)
            if a != b:
                metadata[key] = {"before": a, "after": b}
    if before.machine.name != after.machine.name:
        metadata["machine"] = {"before": before.machine.name, "after": after.machine.name}

    result = {
        "before": before.identity(),
        "after": after.identity(),
        "definition_changed": definition_changed,
        "metadata": metadata,
        **sections,
        "field_changes": field_details,
        "other_changes": other,
        "capabilities": {
            "added": sorted(new_caps - old_caps),
            "removed": sorted(old_caps - new_caps),
        },
    }
    if old_def is None:
        result["before"]["definition_hash"] = definition_fingerprint(old_machine)
    if new_def is None:
        result["after"]["definition_hash"] = definition_fingerprint(new_machine)
    same_state_id = (
        before.state_map is not None
        and after.state_map is not None
        and before.state_map.state_id == after.state_map.state_id
    )
    if definition_changed and same_state_id:
        result["note"] = (
            "The definition changed but state_id did not. A backend that already "
            "holds state for this state_id will refuse the new definition; use a "
            "new state_id or an explicit migration."
        )
    return result


def register(app: click.Group, results: click.Group) -> None:
    @app.group("state")
    def state_group():
        """Validate, inspect, and simulate serialized shared-state machines."""

    @state_group.command("explore")
    @click.argument("path", required=False, type=click.Path(exists=True))
    @click.option(
        "--machine", type=click.Path(exists=True), help="Standalone Machine JSON."
    )
    @click.option(
        "--example",
        help="Bundled example, e.g. appointment_booking or second_price_auction.",
    )
    @click.option(
        "--people",
        type=click.Path(exists=True),
        help="JSON array of interviews with traits, scenario, round and answers.",
    )
    @click.option(
        "--port",
        type=click.IntRange(0, 65535),
        default=0,
        help="Local port. Default picks a free port.",
    )
    @click.option(
        "--no-browser", is_flag=True, help="Print the URL without opening a tab."
    )
    @click.option(
        "--output",
        "html",
        type=click.Path(dir_okay=False),
        help="Export offline HTML and exit. Includes internal state and responses.",
    )
    def state_explore(path, machine, example, people, port, no_browser, html):
        """Explore a trusted local Survey, Jobs, Results or Machine. Stop with Ctrl-C."""
        import sys
        import threading
        from edsl.cli_shared import load_any_object
        from edsl.sharedstate.explorer_server import explore
        from edsl.sharedstate.explorer import EXAMPLES

        if sum(bool(x) for x in (path, machine, example)) > 1 or (people and not path):
            error(
                "USAGE_ERROR",
                "Choose one source. --people requires a Survey or Jobs path.",
                exit_code=EXIT_USAGE,
            )
        if not path and not machine:
            example = example or EXAMPLES[0]
            if example not in EXAMPLES:
                error(
                    "USAGE_ERROR",
                    "Choose an example from " + ", ".join(EXAMPLES),
                    exit_code=EXIT_USAGE,
                )
        try:
            obj = (
                load_any_object(path, preview=True)
                if path
                else _load_machine(machine)
                if machine
                else None
            )
            interviews = read_json_file(people) if people else None
            if html:
                from edsl.sharedstate.explorer import Explorer
                from edsl.sharedstate.standalone import write_replay

                source = (
                    Explorer.example(example)
                    if example
                    else Explorer(obj, people=interviews)
                )
                output(
                    {
                        "path": write_replay(source, html),
                        "title": source.title,
                        "mode": "offline",
                    }
                )
                return
            server = explore(
                obj,
                people=interviews,
                port=port,
                open_browser=not no_browser,
                example=example,
            )
        except Exception as exc:
            error("EXPLORER_ERROR", str(exc), exit_code=EXIT_ERROR)
        try:
            output(
                {
                    "url": server.url,
                    "mode": server.source.mode,
                    "title": server.source.title,
                }
            )
            sys.stdout.flush()
            threading.Event().wait()
        except KeyboardInterrupt:
            pass
        finally:
            server.close()

    @state_group.command("stress-test")
    @click.argument("path", required=False, type=click.Path(exists=True))
    @click.option("--example", help="A bundled survey example.")
    @click.option(
        "--people",
        type=click.Path(exists=True),
        help="Interview list with traits and answers.",
    )
    @click.option(
        "--simulations", type=click.IntRange(min=1), default=20, show_default=True
    )
    @click.option(
        "--concurrency", type=click.IntRange(min=1), default=2, show_default=True
    )
    @click.option(
        "--seed", type=int, default=0, show_default=True, help="First schedule seed."
    )
    @click.option(
        "--require-no-rejections",
        is_flag=True,
        help="Treat every rejected command as a failure.",
    )
    @click.option(
        "--output",
        "html",
        type=click.Path(dir_okay=False),
        help="Offline HTML report with failure replays.",
    )
    def state_stress(
        path,
        example,
        people,
        simulations,
        concurrency,
        seed,
        require_no_rejections,
        html,
    ):
        """Test seeded interleavings of a local survey. Failed checks exit 5."""
        from edsl.cli_shared import load_any_object
        from edsl.sharedstate.explorer import Explorer
        from edsl.sharedstate.stress import stress_test

        if bool(path) == bool(example):
            error(
                "USAGE_ERROR",
                "Supply one Survey or Jobs path or --example.",
                exit_code=EXIT_USAGE,
            )
        try:
            source = (
                Explorer.example(example)
                if example
                else load_any_object(path, preview=True)
            )
            report = stress_test(
                source,
                people=read_json_file(people) if people else None,
                simulations=simulations,
                concurrency=concurrency,
                seed=seed,
                require_no_rejections=require_no_rejections,
                output=html,
            )
        except Exception as exc:
            error("STRESS_TEST_ERROR", str(exc), exit_code=EXIT_ERROR)
        if report["failed"]:
            error(
                "INVARIANT_FAILURE",
                f"{report['failed']} of {simulations} simulations failed.",
                suggestion="Inspect the report or rerun one failing seed with --simulations 1.",
                details=[report],
                exit_code=EXIT_VALIDATION,
            )
        output(report)

    @state_group.command("validate")
    @click.option(
        "--file",
        "file_path",
        required=True,
        help="Machine JSON, SharedStateMap JSON, a SharedStateMap .ep package, or - for stdin.",
    )
    @click.option("--ref", default=None, help="Commit, tag, or branch of a .ep package.")
    def state_validate(file_path, ref):
        """Validate a state machine definition or a SharedStateMap package."""
        source = _load_source(file_path, ref)
        machine = source.machine
        from edsl.sharedstate.dsl_runtime import Runtime

        data = {
            "valid": True,
            **source.identity(),
            "name": machine.name,
            "fields": sorted(machine.fields),
            "commands": sorted(machine.commands),
            "required_capabilities": machine.required_capabilities(),
        }
        try:
            runtime = Runtime()
            initial = runtime.initial_state(machine)
            data["locally_executable"] = True
            data["initial_state"] = initial
            data["initial_view"] = runtime.render_view(machine, initial)
        except Exception as exc:
            data["locally_executable"] = False
            data["execution_error"] = str(exc)
        output(data)

    @state_group.command("inspect")
    @click.option(
        "--file",
        "file_path",
        required=True,
        help="Machine JSON, SharedStateMap JSON, a SharedStateMap .ep package, or - for stdin.",
    )
    @click.option("--ref", default=None, help="Commit, tag, or branch of a .ep package.")
    def state_inspect(file_path, ref):
        """Summarize a machine definition and its available commands."""
        source = _load_source(file_path, ref)
        machine = source.machine
        output(
            {
                **source.identity(),
                "name": machine.name,
                "version": 1,
                "constants": machine.constants,
                "fields": machine.to_dict()["fields"],
                "commands": {
                    name: {
                        "inputs": sorted(command.inputs),
                        "effects": len(command.effects),
                        "timing": command.timing,
                        "requires_condition": command.require is not None,
                    }
                    for name, command in machine.commands.items()
                },
                "view_fields": sorted(machine.view),
                "has_completion_condition": machine.complete_when is not None,
                "close_effects": len(machine.close_effects),
                "algorithms": list(machine.algorithms),
                "required_capabilities": machine.required_capabilities(),
            }
        )

    @state_group.command("simulate")
    @click.option(
        "--file",
        "file_path",
        required=True,
        help="Machine JSON, SharedStateMap JSON, or a SharedStateMap .ep package.",
    )
    @click.option("--ref", default=None, help="Commit, tag, or branch of a .ep package.")
    @click.option(
        "--transitions",
        required=True,
        type=click.Path(),
        help="JSON array of {command, inputs} transitions.",
    )
    def state_simulate(file_path, ref, transitions):
        """Run transitions against a machine locally and return each state/view."""
        source = _load_source(file_path, ref)
        machine = source.machine
        transition_data = read_json_file(transitions)
        if isinstance(transition_data, dict):
            transition_data = transition_data.get("transitions")
        if not isinstance(transition_data, list):
            error(
                "USAGE_ERROR",
                "Transitions must be a JSON array or an object with a transitions array.",
                exit_code=EXIT_USAGE,
            )

        from edsl.sharedstate.dsl_runtime import Runtime

        runtime = Runtime()
        try:
            state = runtime.initial_state(machine)
            steps = []
            for index, transition in enumerate(transition_data):
                if not isinstance(transition, dict) or not isinstance(
                    transition.get("command"), str
                ):
                    error(
                        "USAGE_ERROR",
                        f"Transition {index} must contain a command string and inputs object.",
                        exit_code=EXIT_USAGE,
                    )
                inputs = transition.get("inputs", {})
                if not isinstance(inputs, dict):
                    error(
                        "USAGE_ERROR",
                        f"Transition {index} inputs must be an object.",
                        exit_code=EXIT_USAGE,
                    )
                result = runtime.execute(
                    machine,
                    state,
                    transition["command"],
                    inputs,
                    current=transition.get("current"),
                )
                state = result.state
                steps.append(
                    {
                        "index": index,
                        "event": result.event,
                        "state": state,
                        "view": runtime.render_view(
                            machine, state, current=transition.get("current")
                        ),
                        "complete": runtime.complete(machine, state),
                    }
                )
            output(
                {
                    **source.identity(),
                    "machine": machine.name,
                    "initial_state": runtime.initial_state(machine),
                    "steps": steps,
                    "final_state": state,
                }
            )
        except SystemExit:
            raise
        except Exception as exc:
            error(
                "VALIDATION_ERROR",
                f"Simulation failed: {exc}",
                exit_code=EXIT_VALIDATION,
            )

    @state_group.command("create")
    @click.option("--machine", "machine_path", required=True, help="Machine JSON file, or - for stdin.")
    @click.option("--state-id", required=True, help="Stable id for the state space this definition governs.")
    @click.option("--description", default="", help="One-line description stored with the package.")
    @click.option(
        "--name",
        "machine_name",
        default=None,
        help="Handle name for the machine in surveys (board in shared_state.board). Default: the machine name in snake_case.",
    )
    @click.option("--save", "save_path", required=True, help="Destination .ep package, .json, or - for raw JSON.")
    def state_create(machine_path, state_id, description, machine_name, save_path):
        """Wrap a Machine in a versioned SharedStateMap package.

        \b
        Examples:
          ep state create --machine board.json --state-id high-scores-v1 --save board.ep
          ep state validate --file board.ep
          ep state diff board.ep --from HEAD~1
        """
        import re
        from pathlib import Path

        from edsl.sharedstate import SharedState, SharedStateMap

        source = _load_source(machine_path)
        if source.state_map is not None:
            error(
                "USAGE_ERROR",
                "--machine expects Machine JSON, not a SharedStateMap.",
                suggestion="Save the SharedStateMap directly, or pass the machine definition.",
                exit_code=EXIT_USAGE,
            )
        name = machine_name or re.sub(r"(?<!^)(?=[A-Z])", "_", source.machine.name).lower()
        if save_path.endswith(".ep") and Path(save_path).exists():
            error(
                "FILE_EXISTS",
                f"{save_path} already exists.",
                suggestion="Choose a new path. To version an existing package, load it, change it, and save it with .git.save().",
                exit_code=EXIT_USAGE,
            )
        try:
            state_map = SharedStateMap(
                SharedState(**{name: source.machine}), state_id=state_id, description=description
            )
        except Exception as exc:
            error("VALIDATION_ERROR", str(exc), exit_code=EXIT_VALIDATION)
        from edsl.cli_shared import save_edsl_object

        saved = save_edsl_object(state_map, save_path, sync_coop=False)
        if saved.get("raw_output"):
            return
        output({**_Source(source.machine, state_map, saved.get("commit")).identity(), "saved": saved})

    @state_group.command("diff")
    @click.argument("before")
    @click.argument("after", required=False)
    @click.option("--from", "from_ref", default=None, help="Ref of BEFORE (a .ep). Default HEAD~1 when AFTER is omitted.")
    @click.option("--to", "to_ref", default=None, help="Ref of AFTER, or of BEFORE when AFTER is omitted. Default HEAD.")
    def state_diff(before, after, from_ref, to_ref):
        """Summarize what changed between two shared-state definitions.

        Compare two revisions of one package, or two files of any supported kind.

        \b
        Examples:
          ep state diff board.ep                      # HEAD~1 vs HEAD
          ep state diff board.ep --from v1 --to v2
          ep state diff old-machine.json board.ep
        """
        if after is None:
            if not before.endswith(".ep"):
                error(
                    "USAGE_ERROR",
                    "Comparing revisions needs a .ep package; pass two files to compare JSON definitions.",
                    exit_code=EXIT_USAGE,
                )
            old = _load_source(before, from_ref or "HEAD~1")
            new = _load_source(before, to_ref or "HEAD")
        else:
            old = _load_source(before, from_ref)
            new = _load_source(after, to_ref)
        output(diff_sources(old, new))

    @results.command("state")
    @click.option(
        "--file", "file_path", required=True, help="Results .ep, JSON, or JSON.gz file."
    )
    @click.option(
        "--binding",
        type=int,
        default=None,
        help="Return one shared-state binding by zero-based index.",
    )
    def results_state(file_path, binding):
        """Inspect shared-state bindings and snapshots stored in Results."""
        try:
            result = load_results_object(file_path)
        except Exception as exc:
            error(
                "VALIDATION_ERROR",
                f"Failed to load Results: {exc}",
                exit_code=EXIT_ERROR,
            )
        shared_state = result.shared_state
        if not shared_state:
            error(
                "NOT_FOUND",
                "Results contain no shared-state data.",
                suggestion="Run a Jobs package configured with shared state and save the resulting Results.",
                exit_code=EXIT_NOT_FOUND,
            )
        bindings = (
            shared_state.get("bindings", []) if isinstance(shared_state, dict) else []
        )
        if binding is not None:
            if binding < 0 or binding >= len(bindings):
                error(
                    "NOT_FOUND",
                    f"Shared-state binding index {binding} is out of range.",
                    suggestion=f"Available bindings: 0 through {max(0, len(bindings) - 1)}.",
                    exit_code=EXIT_NOT_FOUND,
                )
            output({"binding_index": binding, "binding": bindings[binding]})
        else:
            output({"binding_count": len(bindings), "shared_state": shared_state})
