"""Export a self-contained offline experiment walkthrough."""

from pathlib import Path
import webbrowser
import click
from edsl.cli_shared import output, error, EXIT_VALIDATION


def register_explain_command(group):
    @group.command("explain")
    @click.option("--file", "file_path", required=True, type=click.Path(exists=True))
    @click.option("--output", "path", required=True, type=click.Path(path_type=Path))
    @click.option(
        "--open", "open_browser", is_flag=True, help="Open the saved HTML walkthrough."
    )
    def explain(file_path, path, open_browser):
        """Explain any built workflow experiment as offline interactive HTML."""
        from .orchestration import _load_experiment
        from edsl.workflows.explain import render_html

        experiment = _load_experiment(file_path)
        try:
            if path.suffix.lower() != ".html":
                raise ValueError("Choose an .html output file")
            # Exclusive creation prevents overwriting the input or another report.
            html = render_html(experiment)
            with path.open("x", encoding="utf-8") as stream:
                stream.write(html)
            opened = webbrowser.open(path.resolve().as_uri()) if open_browser else False
            output(
                {
                    "path": str(path.resolve()),
                    "format": "html",
                    "steps": len(experiment.workflow.steps),
                    "participants": len(experiment.agents),
                    "model_calls": 0,
                    "browser_open_requested": open_browser,
                    "browser_opened": opened,
                }
            )
        except Exception as exc:
            error("VALIDATION_ERROR", str(exc), exit_code=EXIT_VALIDATION)
