"""Add a serializable human readiness barrier to a built experiment."""

from pathlib import Path

import click

from edsl.cli_shared import EXIT_USAGE, EXIT_VALIDATION, error, output


def register_readiness_command(group):
    @group.command("add-readiness")
    @click.option(
        "--file",
        "file_path",
        required=True,
        type=click.Path(exists=True, dir_okay=False),
    )
    @click.option(
        "--name", default="ready", show_default=True, help="Step name prefix."
    )
    @click.option("--text", help="Instructions for the human acknowledgement.")
    @click.option(
        "--output", "output_path", required=True, type=click.Path(path_type=Path)
    )
    def add_readiness(file_path, name, text, output_path):
        """Require every human to be ready before any original step opens."""
        from edsl.workflows.readiness import DEFAULT_TEXT
        from edsl.workflows.readiness import add_readiness as compile_gate

        from .orchestration import _load_experiment

        if output_path.exists():
            error("USAGE_ERROR", "Choose a new experiment file.", exit_code=EXIT_USAGE)
        experiment = _load_experiment(file_path)
        try:
            updated, receipt = compile_gate(
                experiment, name=name, text=DEFAULT_TEXT if text is None else text
            )
            updated.save(output_path)
        except (ValueError, TypeError, KeyError, OSError) as exc:
            error("VALIDATION_ERROR", str(exc), exit_code=EXIT_VALIDATION)
        output({"path": str(output_path), **receipt})
