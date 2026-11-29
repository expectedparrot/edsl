"""Object inspection commands for the EDSL CLI."""

from __future__ import annotations

from pathlib import Path
import os
import shlex
from tempfile import TemporaryDirectory

import click

from edsl.cli_shared import (
    EXIT_ERROR,
    EXIT_USAGE,
    error,
    jsonable,
    load_any_object,
    load_git_object,
    markdown_page,
    output,
    raw_output_written,
    save_edsl_object,
)


def register(app: click.Group) -> None:
    @app.command("inspect")
    @click.argument("target")
    @click.option(
        "--ref",
        help="Inspect a saved revision of a local .ep file (commit, tag or HEAD~1). Use ep log to list commits. With --save, write a fresh copy.",
    )
    @click.option(
        "--type",
        "object_type",
        default=None,
        help="Expected remote object type when inspecting a UUID or URL.",
    )
    @click.option(
        "--sample",
        default=None,
        type=int,
        help="Number of JSON summary samples (default 3).",
    )
    @click.option(
        "--markdown", is_flag=True, help="Print a page of Markdown to stdout."
    )
    @click.option("--page", type=int, help="One-based Markdown page (default 1).")
    @click.option(
        "--page-size",
        "--page_size",
        type=int,
        help="Entries per Markdown page (default 10).",
    )
    @click.option(
        "--save",
        "save_path",
        default=None,
        help="Save the inspected object to a local .ep package or serialized file.",
    )
    def inspect_object(
        target: str,
        ref: str | None,
        object_type: str | None,
        sample: int | None,
        markdown: bool,
        page: int | None,
        page_size: int | None,
        save_path: str | None,
    ):
        """Inspect a local EDSL object package/file or remote object.

        \b
        Examples:
          ep inspect survey.ep
          ep inspect survey.ep --ref HEAD~1 --save pilot.ep
          ep inspect agents.ep --sample 5
          ep inspect results.ep --sample 10
          ep inspect <uuid> --type Survey
          ep inspect <uuid> --type AgentList --save agents.ep
          ep inspect agents.ep --markdown --page 2 --page-size 5
          ep inspect prompt.json
        """
        try:
            if markdown and (sample is not None or save_path == "-"):
                error(
                    "USAGE_ERROR",
                    "Use --page-size for Markdown and a file path for --save.",
                    exit_code=EXIT_USAGE,
                )
            if not markdown and (page is not None or page_size is not None):
                error(
                    "USAGE_ERROR",
                    "Pagination requires --markdown.",
                    exit_code=EXIT_USAGE,
                )
            if ref is None:
                obj = load_any_object(
                    target, expected_object_type=object_type, preview=markdown
                )
            else:
                source = Path(target)
                if not source.is_file() or source.suffix != ".ep":
                    error(
                        "USAGE_ERROR",
                        "--ref requires a local .ep file.",
                        exit_code=EXIT_USAGE,
                    )
                if not ref.strip() or ref.startswith("-"):
                    error(
                        "USAGE_ERROR",
                        "Choose a revision from ep log.",
                        exit_code=EXIT_USAGE,
                    )
                obj = load_git_object(source, ref=ref, sync_coop=False)
            if markdown:
                rendered = markdown_page(obj, page, page_size)
                if save_path:
                    _save_inspected(obj, save_path, ref)
                click.echo(rendered)
                return
            data = _summary(obj, sample=3 if sample is None else max(0, sample))
            from edsl.language_models.output_token_policy import token_limit_warnings

            model_warnings = token_limit_warnings(getattr(obj, "models", []))
            if ref is not None:
                data["revision"] = {
                    "ref": ref,
                    "commit": obj.git.commit,
                    "preview_command": shlex.join(
                        ["ep", "inspect", target, "--ref", obj.git.commit, "--markdown"]
                    ),
                }
            if save_path:
                data["saved"] = _save_inspected(obj, save_path, ref)
                if raw_output_written(data["saved"]):
                    return
            output(
                data,
                warnings=[
                    {"code": "LOW_REASONING_OUTPUT_LIMIT", "message": message}
                    for message in model_warnings
                ],
            )
        except SystemExit:
            raise
        except Exception as e:
            error(
                "INSPECT_ERROR",
                f"Failed to inspect object: {e}",
                suggestion=(
                    "Use ep log to list the package revisions."
                    if ref is not None
                    else "Check the path, UUID, URL, or --type value."
                ),
                exit_code=EXIT_ERROR,
            )


def _save_inspected(obj, save_path: str, ref: str | None):
    if ref is None or save_path == "-":
        return save_edsl_object(obj, save_path)

    # The normal .ep writer appends history when the destination exists.
    # A historical export must instead start an independent package.
    destination = Path(save_path)
    if destination.suffix not in {".ep", ".json"} and not destination.name.endswith(
        ".json.gz"
    ):
        error(
            "USAGE_ERROR",
            "Use a .ep, .json, or .json.gz filename for the revision.",
            exit_code=EXIT_USAGE,
        )
    if destination.exists() or destination.is_symlink():
        error(
            "USAGE_ERROR",
            "Choose a new output path for the revision.",
            exit_code=EXIT_USAGE,
        )
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent) as directory:
        saved = save_edsl_object(obj, str(Path(directory) / destination.name))
        try:
            os.link(saved["path"], destination)
        except FileExistsError:
            error(
                "USAGE_ERROR",
                "Choose a new output path for the revision.",
                exit_code=EXIT_USAGE,
            )
    return {**saved, "path": str(destination)}


def _summary(obj, sample: int) -> dict:
    class_name = type(obj).__name__
    data = {
        "object_type": class_name,
        "length": len(obj) if hasattr(obj, "__len__") else None,
    }

    if class_name == "Survey":
        questions = getattr(obj, "questions", [])
        data.update(
            {
                "question_count": len(questions),
                "question_names": list(getattr(obj, "question_names", [])),
                "question_types": [
                    getattr(q, "question_type", type(q).__name__) for q in questions
                ],
            }
        )
    elif class_name == "AgentList":
        data.update(
            {
                "agent_count": len(obj),
                "trait_keys": _agent_trait_keys(obj),
                "sample": [_agent_summary(agent) for agent in list(obj)[:sample]],
            }
        )
    elif class_name == "ScenarioList":
        data.update(
            {
                "scenario_count": len(obj),
                "keys": _scenario_keys(obj),
                "sample": [jsonable(dict(scenario)) for scenario in list(obj)[:sample]],
            }
        )
    elif class_name == "ModelList":
        data.update(
            {
                "model_count": len(obj),
                "models": [
                    {
                        "model_name": getattr(model, "model", None),
                        "service_name": getattr(model, "_inference_service_", None),
                    }
                    for model in list(obj)[:sample or len(obj)]
                ],
            }
        )
    elif class_name == "Jobs":
        from edsl.language_models.output_token_policy import model_token_policy

        survey = getattr(obj, "survey", None)
        data.update(
            {
                "question_count": len(getattr(survey, "questions", []) or []),
                "question_names": list(getattr(survey, "question_names", []) or []),
                "agent_count": _safe_len(getattr(obj, "agents", None)),
                "scenario_count": _safe_len(getattr(obj, "scenarios", None)),
                "model_count": _safe_len(getattr(obj, "models", None)),
                "output_token_policies": [
                    model_token_policy(model) for model in obj.models
                ],
            }
        )
    elif class_name == "Results":
        columns = sorted(getattr(obj, "columns", []) or [])
        data.update(
            {
                "result_count": len(obj),
                "completion": obj.completion_summary(),
                "columns": columns,
                "answer_columns": [c for c in columns if c.startswith("answer.")],
                "scenario_columns": [c for c in columns if c.startswith("scenario.")],
                "agent_columns": [c for c in columns if c.startswith("agent.")],
                "model_columns": [c for c in columns if c.startswith("model.")],
            }
        )
    elif class_name == "Prompt":
        data.update(_prompt_summary(obj))
    else:
        path = Path(str(obj))
        data["repr"] = str(path) if path.exists() else repr(obj)

    return data


def _prompt_summary(prompt) -> dict:
    """Describe a prompt's text and template variables without rendering it."""
    from jinja2 import TemplateError

    text = str(prompt)
    try:
        template_variables = sorted(set(prompt.template_variables()))
        template_error = None
    except TemplateError as e:
        template_variables = []
        template_error = str(e)
    return {
        "character_count": len(text),
        "line_count": len(text.splitlines()),
        "template_variables": template_variables,
        "template_error": template_error,
        "text": text,
    }


def _safe_len(value) -> int | None:
    try:
        return len(value) if value is not None else 0
    except TypeError:
        return None


def _agent_trait_keys(agent_list) -> list[str]:
    keys = set()
    for agent in agent_list:
        keys.update((getattr(agent, "traits", None) or {}).keys())
    return sorted(keys)


def _agent_summary(agent) -> dict:
    return {
        "name": getattr(agent, "name", None),
        "traits": jsonable(getattr(agent, "traits", {}) or {}),
    }


def _scenario_keys(scenario_list) -> list[str]:
    keys = set()
    for scenario in scenario_list:
        keys.update(dict(scenario).keys())
    return sorted(keys)
