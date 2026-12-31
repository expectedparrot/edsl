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


def _measurement_option(flag, *, required=False):
    return click.option(
        flag,
        "measure",
        multiple=True,
        required=required,
        type=(str, click.Choice(["count", "sum", "mean", "median"]), str),
        metavar="NAME OP COLUMN",
        help="Summarize a recorded collection with count, sum, mean or median. Repeatable.",
    )


def _measurements(specs):
    from edsl.sharedstate import field, reduce

    expressions = {}
    for name, op, column in specs:
        if name in expressions:
            raise ValueError(f"Duplicate measurement: {name}")
        source = field(column)
        expressions[name] = source.length() if op == "count" else reduce(op, source)
    return expressions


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


def _compile_definition(path, example):
    from importlib import import_module
    from pathlib import Path

    from edsl.sharedstate import Machine, SharedState, SharedStateMap

    if example:
        from edsl.examples.shared_state.machine_primitives.__main__ import EXAMPLES

        if example not in EXAMPLES:
            raise ValueError("Choose an example from " + ", ".join(EXAMPLES))
        return import_module(
            f"edsl.examples.shared_state.machine_primitives.{example}"
        ).build_machine()
    if Path(path).is_dir() or Path(path).suffix == ".ep":
        from edsl import Jobs, Survey
        from edsl.cli_shared import load_any_object
        from edsl.sharedstate.explorer import survey_flow
        from edsl.sharedstate.model import StateStep

        source = load_any_object(path, preview=True)
        survey = source.survey if isinstance(source, Jobs) else source
        if not isinstance(survey, Survey):
            raise ValueError("Expected a Survey or Jobs package")
        machines = {}
        for _, step in survey_flow(survey):
            if isinstance(step, StateStep):
                machine = step.definition.machines[step.target]
                previous = machines.setdefault(step.target, machine)
                if previous.to_dict() != machine.to_dict():
                    raise ValueError(f"Conflicting definitions for {step.target}")
        if not machines:
            raise ValueError("Survey has no shared-state bindings")
        return SharedState(**machines)
    data = read_json_file(path)
    if not isinstance(data, dict):
        raise ValueError("Expected a JSON object")
    if data.get("type") == "simulation":
        from edsl.sharedstate import Simulation

        return Simulation.from_dict(data)
    if data.get("type") == "shared_state_definition":
        return SharedState.from_dict(data)
    if data.get("type") == "shared_state_map":
        return SharedStateMap.from_dict(data).definition
    return Machine.from_dict(data)


def register(app: click.Group, results: click.Group) -> None:
    @app.group("state")
    def state_group():
        """Build, validate, inspect, simulate, explore, and compile shared-state machines."""

    from .state_author import register as register_author

    register_author(state_group)
    from .state_syntax import register as register_syntax

    register_syntax(state_group)
    from .state_evaluate import register as register_evaluate

    register_evaluate(state_group)

    @state_group.command("compile")
    @click.argument("path", required=False, type=click.Path(exists=True))
    @click.option(
        "--file", "file_path", type=click.Path(exists=True), help="Alias for PATH."
    )
    @click.option(
        "--example", help="Bundled machine, e.g. survey_quota or double_auction."
    )
    @click.option(
        "--target",
        type=click.Choice(["rust", "native", "wasm", "server"]),
        default="rust",
        show_default=True,
    )
    @click.option(
        "--no-cache",
        is_flag=True,
        help="Build without storing or using a cached binary.",
    )
    @click.option(
        "-o",
        "--output",
        "destination",
        required=True,
        type=click.Path(),
        help="New Cargo directory (rust) or binary file (native, wasm, server).",
    )
    def state_compile(path, file_path, example, target, no_cache, destination):
        """Compile Machine, SharedState or Simulation JSON, or a local Survey/Jobs .ep.

        Simulation plans support rust source and native executable targets.

        The server target embeds an HTTP API with /docs and /openapi.json.
        Run it with EDSL_SERVER_TOKEN set. Other targets need a host for storage.
        Binary builds require Cargo and may fetch locked dependencies.
        """
        from edsl.sharedstate.exceptions import SharedStateError

        if sum(bool(x) for x in (path, file_path, example)) != 1:
            error(
                "USAGE_ERROR",
                "Choose one PATH, --file or --example.",
                exit_code=EXIT_USAGE,
            )
        try:
            compiled = _compile_definition(path or file_path, example).compile()
        except (
            SharedStateError,
            ValueError,
            TypeError,
            KeyError,
            AttributeError,
        ) as exc:
            error("VALIDATION_ERROR", str(exc), exit_code=EXIT_VALIDATION)
        try:
            result = (
                compiled.write(destination)
                if target == "rust"
                else compiled.build(destination, target=target, cache=not no_cache)
            )
        except ValueError as exc:
            error("VALIDATION_ERROR", str(exc), exit_code=EXIT_VALIDATION)
        except (OSError, RuntimeError) as exc:
            error("BUILD_ERROR", str(exc), exit_code=EXIT_ERROR)
        output(
            {
                "target": target,
                "path": str(result),
                "machines": list(compiled.names),
                "native_modules": compiled.native_modules,
            }
        )

    @state_group.command("plan")
    @click.argument(
        "path", required=False, type=click.Path(exists=True, dir_okay=False)
    )
    @click.option("--example", type=click.Choice([
        "opinions", "epidemic", "market", "schelling", "double_auction", "posted_price"
    ]))
    @click.option(
        "--grid", help="JSON object of parameter names to lists, or a JSON file."
    )
    @_measurement_option("--measure")
    @click.option("--repetitions", type=click.IntRange(min=1))
    @click.option("--seed", type=click.IntRange(min=0))
    @click.option("--max-rounds", type=click.IntRange(min=1))
    @click.option("--trace/--no-trace", default=None)
    @click.option("--history/--no-history", default=None)
    @click.option("-o", "--output", "destination", type=click.Path(dir_okay=False))
    def state_plan(path, example, grid, measure, destination, **settings):
        """Check or configure a simulation plan without executing it."""
        from dataclasses import replace
        from edsl.cli_shared import load_json_object
        from edsl.sharedstate import Simulation
        from edsl.examples.shared_state import simulation_plans

        if bool(path) == bool(example):
            error(
                "USAGE_ERROR",
                "Supply one plan PATH or --example.",
                exit_code=EXIT_USAGE,
            )
        try:
            if example == "schelling":
                from edsl.examples.shared_state.schelling import schelling

                plan = schelling(seed=settings["seed"] if settings["seed"] is not None else 42)
            elif example in ("double_auction", "posted_price"):
                from edsl.examples.shared_state.supply_auction import market

                plan = market(posted_price=50 if example == "posted_price" else None)
            elif example:
                plan = getattr(simulation_plans, example)()
            else:
                plan = Simulation.from_dict(read_json_file(path))
            if grid is not None:
                plan = plan.grid(**load_json_object(grid))
            if measure:
                plan = plan.measure(**_measurements(measure))
            plan = replace(plan, **{k: v for k, v in settings.items() if v is not None})
            if destination:
                with open(destination, "x", encoding="utf-8") as stream:
                    stream.write(plan.to_json())
        except (TypeError, ValueError) as exc:
            error("VALIDATION_ERROR", str(exc), exit_code=EXIT_VALIDATION)
        except OSError as exc:
            error("FILE_ERROR", str(exc), exit_code=EXIT_ERROR)
        output(
            {
                "runs": plan.run_count,
                "measurements": list(plan.measurements),
                "machines": list(plan.machines),
                "max_rounds": plan.max_rounds,
                "path": destination,
            }
        )

    @state_group.command("measure")
    @click.argument("path", type=click.Path(exists=True, dir_okay=False))
    @_measurement_option("--add", required=True)
    @click.option(
        "-o", "--output", "destination", required=True, type=click.Path(dir_okay=False)
    )
    def state_measure(path, measure, destination):
        """Add columns to saved simulation tables offline without running the plan."""
        from pathlib import Path
        from edsl.sharedstate import SimulationResults

        try:
            results = SimulationResults.from_json(Path(path).read_text(encoding="utf-8"))
            expressions = _measurements(measure)
            saved = results.measure(**expressions).to_json()
            with open(destination, "x", encoding="utf-8") as stream:
                stream.write(saved)
        except (TypeError, ValueError) as exc:
            error("VALIDATION_ERROR", str(exc), exit_code=EXIT_VALIDATION)
        except OSError as exc:
            error("FILE_ERROR", str(exc), exit_code=EXIT_ERROR)
        output(
            {
                "runs": len(results.rows["runs"]),
                "measurements": list(expressions),
                "path": destination,
            }
        )

    @state_group.command("run-plan")
    @click.argument("path", type=click.Path(exists=True, dir_okay=False))
    @click.option(
        "--backend",
        type=click.Choice(["python", "rust"]),
        default="python",
        show_default=True,
    )
    @click.option(
        "-o", "--output", "destination", required=True, type=click.Path(dir_okay=False)
    )
    @click.option(
        "--replay",
        type=click.Path(exists=True, dir_okay=False),
        help="Use the decisions in saved simulation results without model calls.",
    )
    @click.option(
        "--optimize", is_flag=True,
        help="Specialize a trusted plan with the Rust compiler when supported.",
    )
    def state_run_plan(path, backend, destination, replay, optimize):
        """Run a saved Simulation grid locally and save its JSON tables."""
        from pathlib import Path
        from edsl.sharedstate import Simulation, SimulationResults

        try:
            plan = Simulation.from_dict(read_json_file(path))
            if Path(destination).exists():
                raise FileExistsError(f"Output already exists: {destination}")
            previous = (
                SimulationResults.from_json(Path(replay).read_text(encoding="utf-8"))
                if replay
                else None
            )
            result = plan.run(backend=backend, replay=previous, optimize=optimize)
            with open(destination, "x", encoding="utf-8") as stream:
                stream.write(result.to_json())
        except (TypeError, ValueError) as exc:
            error("VALIDATION_ERROR", str(exc), exit_code=EXIT_VALIDATION)
        except (OSError, RuntimeError) as exc:
            error("SIMULATION_ERROR", str(exc), exit_code=EXIT_ERROR)
        output(
            {
                "path": destination,
                "backend": backend,
                **{k: len(v) for k, v in result.rows.items()},
            }
        )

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

    @state_group.command("check")
    @click.option("--file", "file_path", required=True, help="Serialized Machine JSON.")
    @click.option(
        "--cases",
        required=True,
        help="JSON array of command calls or explicit close operations to try at every state.",
    )
    @click.option(
        "--invariant", help="Boolean view that must hold in each reached state."
    )
    @click.option(
        "--check-completion",
        is_flag=True,
        help="Check whether every reachable state has a path to completion.",
    )
    @click.option(
        "--max-depth", default=12, type=click.IntRange(min=0), show_default=True
    )
    @click.option(
        "--max-states", default=100, type=click.IntRange(min=1), show_default=True
    )
    @click.option(
        "--max-transitions", default=1000, type=click.IntRange(min=1), show_default=True
    )
    @click.option(
        "--diagram",
        is_flag=True,
        help="Include a Mermaid lifecycle diagram in the response.",
    )
    @click.option(
        "--project",
        multiple=True,
        help="Group diagram nodes by this state JSON pointer. Repeatable.",
    )
    def state_check(
        file_path,
        cases,
        invariant,
        check_completion,
        max_depth,
        max_states,
        max_transitions,
        diagram,
        project,
    ):
        """Check reachable states for a finite set of command calls."""
        from edsl.sharedstate.exploration import explore_machine
        from edsl.sharedstate.lifecycle import lifecycle_diagram

        machine = _load_machine(file_path)
        calls = read_json_file(cases)
        try:
            report = explore_machine(
                machine,
                calls,
                invariant=invariant,
                check_completion=check_completion,
                max_depth=max_depth,
                max_states=max_states,
                max_transitions=max_transitions,
            )
            if diagram or project:
                report["diagram"] = lifecycle_diagram(report, project=project)
            output(report)
        except Exception as exc:
            error(
                "VALIDATION_ERROR",
                f"Exploration failed: {exc}",
                exit_code=EXIT_VALIDATION,
            )

    @state_group.command("playground")
    @click.option("--file", "file_path", help="Open a serialized Machine JSON file, or - for stdin.")
    @click.option("--port", type=click.IntRange(0, 65535), default=0, help="Local port (default: an available port).")
    @click.option("--open", "open_browser", is_flag=True, help="Open the explorer in the default browser.")
    def state_playground(file_path, port, open_browser):
        """Serve the interactive machine playground on localhost until interrupted."""
        import sys
        import webbrowser
        from edsl.sharedstate.playground import playground_server

        machine = _load_machine(file_path) if file_path else None
        try:
            server = playground_server(machine, port=port)
        except OSError as exc:
            error("RUN_ERROR", str(exc), exit_code=EXIT_ERROR)
        with server:
            url = f"http://127.0.0.1:{server.server_port}/"
            output({"url": url})
            sys.stdout.flush()
            if open_browser:
                webbrowser.open(url)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass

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
        help="JSON array of command calls or explicit close operations.",
    )
    @click.option(
        "--diagram", is_flag=True, help="Include a Mermaid diagram of this trace."
    )
    @click.option(
        "--project",
        multiple=True,
        help="Group diagram nodes by this state JSON pointer. Repeatable.",
    )
    def state_simulate(file_path, ref, transitions, diagram, project):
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
        from edsl.sharedstate.exploration import execute_call, validate_call

        runtime = Runtime()
        try:
            initial = state = runtime.initial_state(machine)
            closed = False
            steps = []
            for index, transition in enumerate(transition_data):
                try:
                    validate_call(transition)
                except ValueError as exc:
                    error(
                        "USAGE_ERROR",
                        f"Invalid transition {index}: {exc}",
                        exit_code=EXIT_USAGE,
                    )
                result, closed = execute_call(
                    runtime, machine, state, transition, closed=closed
                )
                state = result.state
                steps.append(
                    {
                        "index": index,
                        "event": result.event,
                        "state": state,
                        "closed": closed,
                        "view": runtime.render_view(
                            machine,
                            state,
                            current=transition.get("current"),
                            closed=closed,
                        ),
                        "complete": runtime.complete(machine, state),
                    }
                )
            data = {
                **source.identity(),
                "machine": machine.name,
                "initial_state": initial,
                "steps": steps,
                "final_state": state,
            }
            if diagram or project:
                from edsl.sharedstate.lifecycle import replay_diagram

                data["diagram"] = replay_diagram(
                    initial, transition_data, steps, project=project
                )
            output(data)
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
