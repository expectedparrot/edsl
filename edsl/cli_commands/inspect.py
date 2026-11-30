"""Object inspection commands for the EDSL CLI."""

from __future__ import annotations

from itertools import islice
from pathlib import Path

import click

from edsl.cli_shared import (
    EXIT_ERROR,
    EXIT_USAGE,
    error,
    jsonable,
    load_any_object,
    markdown_page,
    output,
    raw_output_written,
    save_edsl_object,
)


def register(app: click.Group) -> None:
    @app.command("inspect")
    @click.argument("target")
    @click.option(
        "--type",
        "object_type",
        default=None,
        help="Expected remote object type when inspecting a UUID or URL.",
    )
    @click.option("--sheet", help="Preview one worksheet in a local .xlsx workbook.")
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
        object_type: str | None,
        sheet: str | None,
        sample: int | None,
        markdown: bool,
        page: int | None,
        page_size: int | None,
        save_path: str | None,
    ):
        """Inspect an EDSL object or preview sheets in an Excel workbook.

        \b
        Examples:
          ep inspect survey.ep
          ep inspect agents.ep --sample 5
          ep inspect results.ep --sample 10
          ep inspect <uuid> --type Survey
          ep inspect <uuid> --type AgentList --save agents.ep
          ep inspect agents.ep --markdown --page 2 --page-size 5
          ep inspect dispatch.xlsx
          ep inspect dispatch.xlsx --sheet Dispatchers --sample 5
          ep inspect prompt.json
        """
        try:
            path = Path(target)
            if path.suffix.lower() == ".xlsx" and path.is_file():
                if markdown or page is not None or page_size is not None or save_path or object_type:
                    error("USAGE_ERROR", "Use --sheet and --sample to inspect an Excel workbook.",
                          "Use ep scenarios create or ep agents create to import it.", EXIT_USAGE)
                output(_workbook_summary(path, sheet, 3 if sample is None else max(0, sample)))
                return
            if sheet is not None:
                error("USAGE_ERROR", "--sheet requires a local .xlsx workbook.", exit_code=EXIT_USAGE)
            if markdown:
                if sample is not None or save_path == "-":
                    error(
                        "USAGE_ERROR",
                        "Use --page-size for Markdown and a file path for --save.",
                        exit_code=EXIT_USAGE,
                    )
                obj = load_any_object(
                    target, expected_object_type=object_type, preview=True
                )
                rendered = markdown_page(obj, page, page_size)
                if save_path:
                    save_edsl_object(obj, save_path)
                click.echo(rendered)
                return
            if page is not None or page_size is not None:
                error(
                    "USAGE_ERROR",
                    "Pagination requires --markdown.",
                    exit_code=EXIT_USAGE,
                )
            obj = load_any_object(target, expected_object_type=object_type)
            data = _summary(obj, sample=3 if sample is None else max(0, sample))
            from edsl.language_models.output_token_policy import token_limit_warnings

            model_warnings = token_limit_warnings(getattr(obj, "models", []))
            if save_path:
                data["saved"] = save_edsl_object(obj, save_path)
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
                suggestion="Check the path, UUID, URL, or --type value.",
                exit_code=EXIT_ERROR,
            )


def _workbook_summary(path: Path, sheet: str | None, sample: int) -> dict:
    from itertools import islice

    try:
        from openpyxl import load_workbook
    except ImportError:
        error("INSPECT_ERROR", "Excel inspection requires openpyxl.",
              "Install the edsl[file-formats] extra.", EXIT_ERROR)

    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        # Chartsheets have titles but cannot be imported as tabular data.
        sheets = {ws.title: ws for ws in workbook.worksheets}
        if sheet is None:
            selected = list(sheets.values())[:10]
        else:
            names = {name.lower(): name for name in sheets}
            if sheet.lower() not in names:
                error("USAGE_ERROR", f"Worksheet {sheet!r} was not found.",
                      "Choose an available worksheet with --sheet.", EXIT_USAGE,
                      details=[{"sheet_names": list(sheets)}])
            selected = [sheets[names[sheet.lower()]]]
        previews = []
        for ws in selected:
            rows = ws.values
            headers = next(rows, ())
            previews.append({"name": ws.title, "headers": list(headers),
                             "sample": list(islice(rows, sample))})
        return {"format": "xlsx", "sheet_names": list(sheets), "sheets": previews}
    finally:
        workbook.close()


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
        records = [_agent_summary(agent) for agent in islice(obj, sample)]
        data.update(
            {
                "agent_count": len(obj),
                "trait_keys": _agent_trait_keys(obj),
                "sample": records,
                "sample_count": len(records),
                "agents_not_shown": len(obj) - len(records),
            }
        )
        if 0 < len(records) < len(obj):
            data["panel_variation"] = {
                "varying_fields": [
                    field for field in ("instruction", "codebook")
                    if any(getattr(agent, field) != getattr(obj[0], field) for agent in obj)
                ],
                "scope": "all agents",
                "inspect_all": f"--sample {len(obj)}",
            }
    elif class_name == "ScenarioList":
        data.update(
            {
                "scenario_count": len(obj),
                "keys": _scenario_keys(obj),
                "sample": [jsonable(dict(scenario)) for scenario in list(obj)[:sample]],
            }
        )
    elif class_name == "ModelList":
        from edsl.cli_commands.models import saved_model_settings

        models = [saved_model_settings(model) for model in obj[:sample]]
        data.update({
            "model_count": len(obj),
            "models": models,
            "sample_count": len(models),
            "models_not_shown": len(obj) - len(models),
        })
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
        keys.update(agent._traits)
    return sorted(keys)


def _agent_summary(agent) -> dict:
    return {
        "name": agent.name,
        "traits": jsonable(agent._traits),
        "has_dynamic_traits": agent.has_dynamic_traits_function,
        "instruction": agent.instruction,
        "instruction_source": "explicit" if agent.set_instructions else "default",
        "codebook": jsonable(agent.codebook or {}),
    }


def _scenario_keys(scenario_list) -> list[str]:
    keys = set()
    for scenario in scenario_list:
        keys.update(dict(scenario).keys())
    return sorted(keys)
