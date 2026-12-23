"""Attach declarative or external players to an existing experiment."""

from pathlib import Path

import click

from edsl.cli_shared import EXIT_VALIDATION, error, output, read_json_file


def register_player_commands(group):
    @group.group("players")
    def players():
        """Configure offline players without changing the game's rules."""

    @players.command("set")
    @click.option(
        "--file",
        "file_path",
        required=True,
        type=click.Path(exists=True, dir_okay=False),
    )
    @click.option(
        "--participant",
        multiple=True,
        required=True,
        help="Exact participant name; repeat for several seats.",
    )
    @click.option(
        "--machine",
        type=click.Path(exists=True, dir_okay=False),
        help="Native Machine JSON; copied into the experiment.",
    )
    @click.option(
        "--command",
        default="decide",
        show_default=True,
        help="Machine command with observation input.",
    )
    @click.option(
        "--adapter", help="Programmatic player identifier resolved at run time."
    )
    @click.option(
        "--config",
        type=click.Path(exists=True, dir_okay=False),
        help="Programmatic player configuration JSON object.",
    )
    @click.option(
        "--initial-state",
        type=click.Path(exists=True, dir_okay=False),
        help="Initial private programmatic player state JSON.",
    )
    @click.option(
        "--output", "output_path", required=True, type=click.Path(path_type=Path)
    )
    def set_players(
        file_path,
        participant,
        machine,
        command,
        adapter,
        config,
        initial_state,
        output_path,
    ):
        from edsl.workflows import programmatic, state_machine
        from edsl.workflows.players import bind_players

        from .orchestration import _load_experiment
        from .state import _load_machine

        try:
            if bool(machine) == bool(adapter):
                raise ValueError("Choose exactly one of --machine or --adapter")
            if machine and (config or initial_state):
                raise ValueError(
                    "Machine constants and initial fields belong in its definition"
                )
            if adapter and command != "decide":
                raise ValueError("--command applies only to machine players")
            if output_path.exists():
                raise ValueError("Choose a new experiment output path")
            experiment = _load_experiment(file_path)
            executor = (
                state_machine(_load_machine(machine), command=command)
                if machine
                else programmatic(
                    adapter,
                    config=read_json_file(config) if config else {},
                    initial_state=read_json_file(initial_state)
                    if initial_state
                    else None,
                )
            )
            updated = bind_players(experiment, participant, executor)
            updated.save(output_path)
        except (ValueError, TypeError, KeyError, OSError) as exc:
            error("VALIDATION_ERROR", str(exc), exit_code=EXIT_VALIDATION)
        output(
            {
                "path": str(output_path),
                "participants": list(participant),
                "executor": executor.kind,
                "execution": "offline",
                "external_adapter": adapter,
            }
        )
