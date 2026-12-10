"""Author recorded live observations alongside a stable participant form."""

from pathlib import Path
from types import SimpleNamespace

import click
from edsl import Survey
from edsl.workflows.observations import validate_live_observation
from .orchestration_author import edit, named


def register_observation_commands(author):
    @author.command("observe")
    @click.option("--step", required=True)
    @click.option(
        "--target",
        multiple=True,
        required=True,
        help="Declared state-read target; repeat for multiple machines.",
    )
    @click.option("--title", required=True)
    @click.option("--text", help="Template using only shared_state and participant.")
    @click.option(
        "--text-file", type=click.Path(exists=True, dir_okay=False, path_type=Path)
    )
    @edit
    def observe(data, step, target, title, text, text_file):
        """Show changing state separately from the frozen decision questions."""
        row = named(data["steps"], step)
        if (text is None) == (text_file is None):
            raise ValueError("Supply exactly one of --text or --text-file")
        if "live_observation" in row["metadata"]:
            raise ValueError(
                "Live observation is already declared; rebuild with the intended configuration"
            )
        config = {
            "version": 1,
            "targets": list(target),
            "title": title,
            "text": text if text_file is None else text_file.read_text(),
            "submission_policy": "latest_state",
        }
        metadata = {**row["metadata"], "live_observation": config}
        validate_live_observation(
            SimpleNamespace(
                metadata=metadata,
                reads=[
                    SimpleNamespace(target=r["target"]) for r in row.get("reads", [])
                ],
                survey=Survey.from_dict(row["survey"]),
            )
        )
        row["metadata"] = metadata
