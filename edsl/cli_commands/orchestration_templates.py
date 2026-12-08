"""Discover, expand and rehearse data-only experiment templates."""

import json
from pathlib import Path
import click
from edsl.cli_shared import EXIT_VALIDATION, error, output


def register_template_commands(group):
    @group.group("templates")
    def templates():
        """Create experiments from portable data templates; no custom Python."""

    @templates.command("list")
    def list_templates():
        from edsl.workflows.templates import template_catalog, load_template

        output(
            {
                "templates": [
                    {
                        k: load_template(name).definition[k]
                        for k in ("name", "description", "family")
                    }
                    for name in template_catalog()
                ]
            }
        )

    @templates.command("show")
    @click.argument("template")
    def show_template(template):
        from edsl.workflows.templates import load_template

        try:
            result = load_template(template).definition
        except Exception as exc:
            error("VALIDATION_ERROR", str(exc), exit_code=EXIT_VALIDATION)
        output(result)

    @templates.command("build")
    @click.argument("template")
    @click.option(
        "--parameters", default="{}", help="Parameter overrides as a JSON object."
    )
    @click.option(
        "--output", "output_path", required=True, type=click.Path(path_type=Path)
    )
    @click.option(
        "--ai-players",
        default=0,
        type=click.IntRange(0, 50),
        help="Last N human roles per group become AI.",
    )
    @click.option("--model")
    @click.option("--service")
    @click.option("--model-parameters", default="{}")
    def build(
        template, parameters, output_path, ai_players, model, service, model_parameters
    ):
        from edsl.workflows.templates import load_template, route_ai_players

        try:
            if output_path.exists():
                raise ValueError("Choose a new experiment file")
            experiment = load_template(template).expand(json.loads(parameters))
            model_options = json.loads(model_parameters)
            if not isinstance(model_options, dict):
                raise ValueError("Model parameters must be a JSON object")
            if ai_players:
                experiment = route_ai_players(
                    experiment,
                    count=ai_players,
                    model=model,
                    service=service,
                    parameters=model_options,
                )
            elif model or service or model_options:
                raise ValueError("Model options require --ai-players")
            experiment.save(output_path)
        except Exception as exc:
            error("VALIDATION_ERROR", str(exc), exit_code=EXIT_VALIDATION)
        output(
            {
                "path": str(output_path),
                "template": experiment.metadata["template"],
                "participants": len(experiment.agents),
                "steps": len(experiment.workflow.steps),
            }
        )

    @templates.command("rehearse")
    @click.argument("template")
    @click.option(
        "--case", "case_name", help="Named case; omit to run every bundled case."
    )
    @click.option(
        "--output", "output_path", required=True, type=click.Path(path_type=Path)
    )
    def rehearse(template, case_name, output_path):
        """Run saved response/check data with no model calls; save durable evidence."""
        from edsl.workflows.templates import load_template, rehearse_template

        try:
            if output_path.exists():
                raise ValueError("Choose a new rehearsal directory")
            spec = load_template(template)
            names = (
                [case_name]
                if case_name
                else [r["name"] for r in spec.definition["rehearsals"]]
            )
            if not names or len(names) != len(set(names)):
                raise ValueError("Templates require uniquely named rehearsal cases")
            if any(
                not name or Path(name).name != name or name in {".", ".."}
                for name in names
            ):
                raise ValueError("Rehearsal names must be simple directory names")
            receipts = [
                rehearse_template(spec, name, output_path / name) for name in names
            ]
        except Exception as exc:
            error("VALIDATION_ERROR", str(exc), exit_code=EXIT_VALIDATION)
        output({"rehearsals": receipts, "output_dir": str(output_path)})
