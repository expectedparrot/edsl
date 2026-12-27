"""Object inspection commands for the EDSL CLI."""

from __future__ import annotations

from itertools import islice
from pathlib import Path
import shlex
from urllib.parse import urlsplit
from uuid import UUID
from shlex import quote

import click

from .jobs import JOB_COMPONENTS

from edsl.cli_shared import (
    cli_object_type,
    EXIT_ERROR,
    EXIT_USAGE,
    EXIT_VALIDATION,
    deserialize_openable_json,
    error,
    jsonable,
    load_any_object,
    load_git_object,
    markdown_page,
    package_content_warning,
    output,
    raw_output_written,
    read_serialized_object,
    save_edsl_object,
    save_new_edsl_object,
)


def register(app: click.Group) -> None:
    @app.command("inspect")
    @click.argument("target")
    @click.option(
        "--ref",
        "--commit",
        help="Inspect a saved revision of a local .ep file (commit, tag or HEAD~1). Use ep log to list commits. With --save, write a fresh copy.",
    )
    @click.option(
        "--type",
        "object_type",
        type=cli_object_type, metavar="TEXT",
        default=None,
        help="Expected EDSL object type, e.g. Survey or survey. Checked before saving a local copy.",
    )
    @click.option("--sheet", help="Preview one worksheet in a local .xlsx workbook.")
    @click.option(
        "--sample",
        default=None,
        type=int,
        help="Number of JSON samples (default 3), including survey questions with wording and choices. Results show answer rows only when requested.",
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
        sheet: str | None,
        sample: int | None,
        markdown: bool,
        page: int | None,
        page_size: int | None,
        save_path: str | None,
    ):
        """Inspect a local object, UUID, URL, or shared owner/alias, check the records in a local CSV, or preview sheets in an Excel workbook.

        \b
        Examples:
          ep inspect survey.ep
          ep inspect survey.ep --ref HEAD~1 --markdown
          ep inspect survey.ep --ref HEAD~1 --save pilot.ep
          ep inspect agents.ep --sample 5
          ep inspect results.ep --sample 10
          ep inspect owner/alias --type Survey --sample 5
          ep inspect owner/alias --type Survey --markdown
          ep results check-assignments results.ep --against jobs.ep --iterations 2
          ep inspect <uuid> --type Survey
          ep inspect <uuid> --type AgentList --save agents.ep
          ep inspect agents.ep --markdown --page 2 --page-size 5
          ep inspect roster.csv --sample 3
          ep inspect dispatch.xlsx
          ep inspect dispatch.xlsx --sheet Dispatchers --sample 5
          ep inspect prompt.json
          ep inspect field-backup.json
          ep surveys offline-inventory first.json second.json

        For invitation contact checks, use ep agents check-contacts with the delivery map.
        """
        try:
            path = Path(target)
            if path.suffix.lower() == ".xlsx" and path.is_file():
                if markdown or page is not None or page_size is not None or save_path or object_type or ref is not None:
                    error("USAGE_ERROR", "Use --sheet and --sample to inspect an Excel workbook.",
                          "Use ep scenarios create or ep agents create to import it.", EXIT_USAGE)
                output(_workbook_summary(path, sheet, 3 if sample is None else max(0, sample)))
                return
            if sheet is not None:
                error("USAGE_ERROR", "--sheet requires a local .xlsx workbook.", exit_code=EXIT_USAGE)
            if path.suffix.lower() == ".csv" and path.is_file():
                if markdown or page is not None or page_size is not None or save_path or object_type or ref is not None:
                    error("USAGE_ERROR", "Use --sample N to preview a CSV file.", exit_code=EXIT_USAGE)
                from .csv_inspection import inspect_csv

                output(inspect_csv(path, 3 if sample is None else max(0, sample)))
                return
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
            if ref is None and path.suffix.lower() == ".json" and path.is_file():
                data = read_serialized_object(path)
                if isinstance(data, dict) and data.get("format") == "edsl.offline-archive":
                    from .survey_offline import _import_preview, archive_record

                    preview = _import_preview([path], save_path if save_path and Path(save_path).suffix == ".ep" else "responses.ep")
                    if save_path or markdown or object_type:
                        error("USAGE_ERROR", "This is an offline interview backup.",
                              suggestion=f"Use the matching field page to preview the import: {preview}",
                              exit_code=EXIT_USAGE)
                    output({**archive_record(path, data), "validated_against_html": False,
                            "dry_run_template": preview})
                    return
                obj = deserialize_openable_json(data, preview=markdown or object_type == "agent")
            elif ref is None:
                obj = load_any_object(
                    target, expected_object_type=object_type, preview=markdown or object_type == "agent"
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
            inspected_commit = obj.git.commit if ref is not None else None
            if object_type and (path.exists() or target == "-"):
                _check_local_type(obj, object_type, target, save_path, inspected_commit)
            if markdown:
                from edsl.jobs import Jobs
                from edsl.results import Results

                rendered = markdown_page(obj, page, page_size)
                if isinstance(obj, Jobs) and ref is None and Path(target).exists():
                    rendered += (
                        "\n\nTo audit the planned interviews across rebuilt jobs, use `ep jobs compare-assignments --help`. "
                        "To choose columns for a schedule CSV, list the assignment fields:\n\n    "
                        + _list_schedule_fields(target)
                    )
                if isinstance(obj, Results) and ref is not None:
                    prompts = _recorded_prompts_command(target, obj.columns, obj.git.commit, 3)
                    if prompts:
                        rendered += (
                            "\n\nTo read the actual user prompts recorded alongside these answers, run"
                            "\n\n    " + prompts
                        )
                if save_path:
                    _save_inspected(obj, save_path, ref)
                click.echo(rendered)
                return
            data = _summary(obj, sample=sample)
            local_file = ref is None and target != "-" and Path(target).exists()
            if local_file and Path(target).is_file():
                data["compare_command"] = shlex.join(["ep", "compare", "--", target, "CANDIDATE_FILE"])
            if data["object_type"] == "Jobs" and path.is_file():
                data = {
                    "command_templates": {
                        "extract_component": _extract_command(target, "COMPONENT", "OUTPUT.ep", inspected_commit)
                    },
                    "extractable_components": list(JOB_COMPONENTS.values()),
                    **data,
                }

            if data["object_type"] == "ModelList" and local_file and obj:
                command = ["ep", "run", "JOB.ep", "--models", target]
                if all(model._inference_service_ == "test" for model in obj):
                    command.append("--local")
                data.setdefault("commands", {})["run_with_job"] = shlex.join(
                    [*command, "--output", "RESULTS.ep"]
                )
            if data["object_type"] == "Jobs" and local_file:
                data["commands"] = {
                    **data.get("commands", {}),
                    **_schedule_commands(obj, target, data["assignment_mode"]),
                    "compare_assignments": "ep jobs compare-assignments --help",
                }
            if data["object_type"] == "ScenarioList" and local_file:
                from .scenario_rows import scenario_export_commands

                data = {"commands": scenario_export_commands(target), **data}
            if data["object_type"] == "AgentList" and local_file and Path(target).is_file():
                source = quote(target)
                data = {
                    "commands": {
                        "show_by_name": f"ep agents show {source} --name NAME",
                        "edit_by_name": f"ep agents edit-item {source} --name NAME --patch PATCH_JSON --output OUTPUT.ep",
                        **data.pop("commands", {}),
                    },
                    **data,
                }
            if local_file and isinstance(data.get("stored_survey"), dict) and data["object_type"] == "Results":
                data["stored_survey"]["compare_command"] = (
                    f"ep results check-survey {quote(target)} --against JOB_OR_SURVEY"
                )
            if data["object_type"] == "Results" and target != "-" and Path(target).exists():
                local_target = f"./{target}" if target.startswith("-") else target
                revision_args = ["--ref", obj.git.commit] if ref is not None else []
                review = shlex.join(["ep", "results", "review", local_target, *revision_args])
                commands = {"review": review, **data.pop("commands", {})}
                prompts = _recorded_prompts_command(
                    local_target, data["columns"], obj.git.commit if ref is not None else None, sample
                )
                if prompts:
                    commands["inspect_recorded_prompts"] = prompts
                from .results_rate import offered_rate_command

                offer_rates = offered_rate_command(obj, local_target) if ref is None else None
                if offer_rates:
                    commands["choice_rates_among_offered"] = offer_rates
                by_group = f"{review} --column ANSWER_COLUMN --group-by GROUP_COLUMN"
                data = {
                    "commands": commands,
                    "command_templates": {
                        "counts_and_means_by_group": by_group,
                        "counts_and_means_by_two_groups": f"{by_group} --group-by SECOND_GROUP_COLUMN",
                    },
                    **data,
                }
            elif data["object_type"] == "Results" and target != "-":
                result_id = _remote_results_uuid(target)
                if result_id:
                    data = {
                        "commands": {
                            "job_status": f"ep jobs status --results {result_id}",
                            "download": f"ep jobs results --results {result_id} --output results.ep",
                            **data.pop("commands", {}),
                        },
                        **data,
                    }
            if local_file and data["object_type"] == "Results" and any(
                q.question_type == "interview" for q in getattr(obj.survey, "questions", ())
            ):
                data["commands"]["interview_turns_help"] = "ep results interview-turns --help"
                data["commands"]["export_interview_quotes_guide"] = (
                    "ep skills show edsl-results-validation --reference references/interview-quotes.md"
                )
            from edsl.language_models.output_token_policy import token_limit_warnings

            warnings = [
                {"code": "LOW_REASONING_OUTPUT_LIMIT", "message": message}
                for message in token_limit_warnings(getattr(obj, "models", []))
            ]
            if data["object_type"] == "FileTree" and "SKILL.md" in obj:
                try:
                    skill = obj.skill_metadata()
                    data["skill"] = {"name": skill["name"], "description": skill["description"]}
                except ValueError as exc:
                    warnings.append({"code": "INVALID_SKILL_METADATA", "message": str(exc)})

            if data["object_type"] == "Results":
                from .results_answer_rows import recorded_type_warnings

                warnings.extend(recorded_type_warnings(obj))
            mismatch = package_content_warning(obj, target, ref=ref)
            if mismatch:
                warnings.append(mismatch)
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
            output(data, warnings=warnings)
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


def _recorded_prompts_command(target, columns, commit, sample):
    if not any(c.startswith("prompt.") and c.endswith("_user_prompt") for c in columns):
        return None
    command = ["ep", "results", "select", "--file", target]
    if commit:
        command.extend(["--ref", commit])
    for family in ("scenario", "answer"):
        if any(c.startswith(family + ".") for c in columns):
            command.extend(["--column", family + ".*"])
    limit = sample if sample is not None and sample > 0 else 3
    command.extend(["--column", "prompt.*_user_prompt", "--limit", str(limit)])
    return shlex.join(command)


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


def _remote_results_uuid(target):
    # Content URLs may also end in owner/alias, which cannot identify a job.
    if target.startswith(("http://", "https://")):
        parts = urlsplit(target).path.strip("/").split("/")
        if len(parts) != 2 or parts[0] != "content":
            return None
        target = parts[1]
    try:
        return UUID(target)
    except ValueError:
        return None


def _extract_command(target, component, destination, ref):
    args = ["ep", "jobs", "extract", "--output", destination]
    if ref is not None:
        args.extend(["--ref", ref])
    return shlex.join([*args, "--", target, component])


def _check_local_type(obj, requested, target, save_path, ref):
    actual = type(obj).__name__
    if requested.casefold() == actual.casefold():
        return

    from edsl.coop.utils import ObjectRegistry

    registry = ObjectRegistry()
    type_name = registry.edsl_class_to_object_type.get(requested, requested)
    expected = registry.object_type_to_edsl_class.get(type_name)
    if expected and isinstance(obj, expected):
        return

    suggestion = "Inspect the file without --type to see its contents."
    component = JOB_COMPONENTS.get(type_name)
    if actual == "Jobs" and component and Path(target).is_file():
        suggestion = _extract_command(target, component, save_path or f"{component}.ep", ref)
    error("OBJECT_TYPE_MISMATCH", f"Expected {requested}, found {actual}.",
          suggestion=suggestion, exit_code=EXIT_VALIDATION)


def _save_inspected(obj, save_path: str, ref: str | None):
    if ref is None or save_path == "-":
        return save_edsl_object(obj, save_path)

    return save_new_edsl_object(obj, save_path)


def _summary(obj, sample: int | None) -> dict:
    explicit_sample = sample is not None
    sample = 3 if sample is None else max(0, sample)
    class_name = type(obj).__name__
    data = {
        "object_type": class_name,
        "length": len(obj) if hasattr(obj, "__len__") else None,
    }

    if class_name in {"Jobs", "Results"}:
        data["assignment_coverage_command"] = "ep results check-assignments RESULTS_FILE --against JOBS_FILE --iterations N"

    if class_name == "Survey":
        from .surveys import _non_default_rules, _question_summary

        questions = getattr(obj, "questions", [])
        data.update(
            {
                "question_count": len(questions),
                "rule_count": len(_non_default_rules(obj)),
                "sample_questions": [_question_summary(q) for q in questions[:sample]],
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
                    field for field in ("instruction", "codebook", "traits_presentation_template")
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
                **obj.assignment_summary(),
                "rehearsal_command": "ep jobs variants JOBS_FILE --help",
                "output_token_policies": [
                    model_token_policy(model) for model in obj.models
                ],
            }
        )
    elif class_name == "Evaluation":
        data.update({
            "question_names": list(obj.survey.question_names),
            "scenario_count": len(obj.scenarios), "agent_count": len(obj.agents),
            "models": [{"service": model.service_name, "model": model.model} for model in obj.models],
            "scenario_fields": sorted({key for scenario in obj.scenarios for key in scenario}),
        })
    elif class_name == "Results":
        columns = sorted(getattr(obj, "columns", []) or [])
        answers = [c for c in columns if c.startswith("answer.")]
        if "randomization.exposure_events" in columns or any(
            c.startswith("raw_model_response.") and c.endswith("_question_presented") for c in columns
        ):
            data["presentation_analysis"] = {
                "command": "ep results sql --help",
                "usage": "Use --exposure QUESTION to query [presented.QUESTION] (1 shown, 0 not shown, NULL unknown) and [has_answer.QUESTION] (1 nonblank, 0 blank). These fields reconcile exposure events and entry flags.",
            }

        named_rows = sum(row.agent.name is not None for row in obj)
        data["agent_names"] = {
            "stored_column": "agent.name",
            "stored_rows": named_rows,
            "unnamed_rows": len(obj) - named_rows,
            "display_column": "agent.agent_name",
            "description": "agent.name is null for unnamed agents. Their display labels are generated during inspection and can change across files.",
        }
        if explicit_sample:
            data["sample"] = [
                {c: jsonable(row.answer.get(c.removeprefix("answer."))) for c in answers}
                for row in islice(obj, sample)
            ]
        data.update(
            {
                "result_count": len(obj),
                "completion": obj.completion_summary(),
                "columns": columns,
                "answer_columns": answers,
                "scenario_columns": [c for c in columns if c.startswith("scenario.")],
                "agent_columns": [c for c in columns if c.startswith("agent.")],
                "model_columns": [c for c in columns if c.startswith("model.")],
            }
        )
    elif class_name == "ResearchAgentSession":
        data.update(session_id=obj.session_id, title=obj.title, description=obj.description,
                    captured_at=obj.captured_at, message_count=len(obj.messages), file_count=len(obj.files),
                    tool_call_count=len(obj.tool_calls), tool_error_count=sum(c["is_error"] for c in obj.tool_calls))
    elif class_name == "FileTree":
        data.update(file_count=len(obj), paths=list(islice(obj, sample)),
                    directory_count=len(obj.directories))
    elif class_name == "Collection":
        data.update(name=obj.name, purpose=obj.purpose, sample=[item.to_dict() for item in obj.items[:sample]])
    elif class_name == "SharedStateMap":
        machine = obj.machine
        data.update(
            state_id=obj.state_id,
            description=obj.description,
            machine_name=obj.machine_name,
            machine=machine.name,
            fields=sorted(machine.fields),
            commands=sorted(machine.commands),
            views=sorted(machine.view),
        )
    elif class_name == "Prompt":
        data.update(_prompt_summary(obj))
    else:
        data["repr"] = str(obj) if isinstance(obj, Path) else repr(obj)

    if class_name in {"Jobs", "Results"}:
        survey = getattr(obj, "survey", None)
        if survey is not None:
            data["stored_survey"] = {
                "question_count": len(survey.questions),
                "sample_questions": [
                    {"question_name": q.question_name, "question_type": q.question_type,
                     "question_text": q.question_text} for q in survey.questions[:sample]
                ],
            }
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
        "traits_presentation_template": agent.traits_presentation_template,
        "codebook": jsonable(agent.codebook or {}),
    }


def _list_schedule_fields(path: str) -> str:
    return f"ep jobs variants -- {quote(path)}"


def _schedule_commands(job, path: str, assignment_mode: str) -> dict[str, str]:
    """Suggest an ordered schedule export using identifiers present across the roster."""
    columns = []
    if assignment_mode != "stored_interviews":
        if job.scenarios:
            for key in sorted(k for k in job.scenarios[0] if isinstance(k, str)):
                if (key == "id" or key.endswith("_id")) and all(
                    scenario.get(key) is not None for scenario in job.scenarios
                ):
                    columns.append(f"scenario.{key}")
        if job.agents and all(agent.name is not None for agent in job.agents):
            columns.append("agent.name")
    coverage_fields = list(columns)
    for axis in ("agent", "scenario"):
        if not any(field.startswith(axis + ".") for field in coverage_fields):
            coverage_fields.append(axis)
    coverage_fields.append("model.model")
    coverage_flags = " ".join(f"--unassigned {quote(field)}" for field in coverage_fields)
    columns.append("model.model")
    if assignment_mode == "treatment_schedule":
        columns.extend(("iteration", "treatment.condition"))
    flags = " ".join(f"--column {quote(field)}" for field in columns)
    return {
        "list_schedule_fields": _list_schedule_fields(path),
        "check_unassigned": f"ep jobs variants {coverage_flags} -- {quote(path)}",
        "export_schedule_csv": f"ep jobs variants --csv schedule.csv {flags} -- {quote(path)}",
    }


def _scenario_keys(scenario_list) -> list[str]:
    keys = set()
    for scenario in scenario_list:
        keys.update(dict(scenario).keys())
    return sorted(keys)
