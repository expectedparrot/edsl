"""Humanize commands for the EDSL CLI."""

from __future__ import annotations

import gzip
import json
import re
import sys
from contextlib import redirect_stdout
from itertools import zip_longest
import shlex
from pathlib import Path
from typing import Optional

import click

from edsl.cli_humanize_helpers import (
    build_route_input as build_route_input_helper,
    build_routes_input as build_routes_input_helper,
    read_optional_text as read_optional_text_helper,
    wait_for_delivery as wait_for_delivery_helper,
)
from edsl.cli_shared import (
    EXIT_AUTH,
    EXIT_ERROR,
    EXIT_NOT_FOUND,
    EXIT_REMOTE,
    EXIT_USAGE,
    EXIT_VALIDATION,
    error,
    jsonable,
    load_git_object,
    load_json_object,
    load_openable_json,
    private_output,
    output,
    read_serialized_object,
)


_ASSET_FORMATS_SUGGESTION = (
    "Accepted formats: PNG, JPEG, WebP, and static GIF, at most 2 MB and 4096 "
    "pixels on each side."
)

_ASSET_NOT_FOUND_PATTERN = re.compile(r"Asset [0-9a-fA-F-]{36} not found")
_ASSET_NOT_FOUND_SUGGESTION = (
    "That asset is not in your library, and you cannot see any survey that uses "
    "it. Ask whoever shared the schema for the image file, then apply the schema "
    "with --logo-file PATH to upload your own copy."
)

# Stands in for the uuid of a --logo-file upload while the schema is built and
# validated, so that nothing is uploaded for a command that fails locally.
_PENDING_LOGO_ASSET_UUID = "00000000-0000-0000-0000-000000000000"


def _load_costable_object(path: Path, *, local=False):
    if path.is_dir() or path.suffix == ".ep":
        return load_git_object(path, sync_coop=not local)
    return load_openable_json(path)


def _load_survey_object(path: str, *, local=False):
    from edsl.surveys import Survey

    obj = _load_costable_object(Path(path), local=local)
    if not isinstance(obj, Survey):
        error(
            "UNSUPPORTED_OBJECT",
            f"Expected a Survey object, got {type(obj).__name__}.",
            exit_code=EXIT_VALIDATION,
        )
    return obj


def _read_json_or_gzip(path: str) -> dict:
    return read_serialized_object(Path(path))


def _validate_humanize_schema(survey, schema: dict, survey_path: str, *, warnings=None) -> None:
    from shlex import join
    from edsl.coop.coop_humanize_schema import validate_humanize_schema, HumanizeSchemaValidationError

    try:
        validate_humanize_schema(survey, schema, warnings=warnings)
    except HumanizeSchemaValidationError:
        entries = schema.get("questions") if isinstance(schema, dict) else None
        for q in survey.questions:
            entry = entries.get(q.question_name) if isinstance(entries, dict) else None
            interview_keys = {"interview_mode", "interview_role", "text_interview_config", "voice_interview_config"}
            if q.question_type != "interview" and isinstance(entry, dict) and interview_keys.intersection(entry):
                command = join(["ep", "surveys", "add-question", survey_path, "--replace",
                                "--question-name", q.question_name, "--question-type", "interview",
                                "--question-text", str(q.question_text), "--question-json",
                                json.dumps({"interview_guide": "Ask about the participant's experience."})])
                error("VALIDATION_ERROR",
                      f"Interview settings on {q.question_name!r} require an interview question. "
                      f"The saved question has type {q.question_type!r}.",
                      suggestion=f"Replace the question in place, adapting the guide, then revalidate: {command}",
                      exit_code=EXIT_VALIDATION)
        raise


def validate_local_schema(survey_path, schema_path, *, answers=None, expect_page_count=None,
                          page_specs=(), assistant_pages=(), wording_cases=None, wording_csv=None):
    """Check the local browser schema, layout, and optional approved copy."""
    try:
        from edsl.coop.coop_humanize_schema import describe_humanize_layout
        from .humanize_interviews import describe_survey_context

        survey = _load_survey_object(survey_path, local=True)
        humanize_schema_data = _read_json_or_gzip(schema_path) if schema_path is not None else {}
        schema_warnings = []
        _validate_humanize_schema(survey, humanize_schema_data, survey_path, warnings=schema_warnings)
        if wording_cases is not None and answers is not None:
            error("USAGE_ERROR", "Choose --answers for one preview or --wording-cases for a suite.", exit_code=EXIT_USAGE)
        if wording_csv is not None and wording_cases is None:
            error("USAGE_ERROR", "--wording-csv requires --wording-cases.", exit_code=EXIT_USAGE)
        samples = load_json_object(answers) if answers is not None else None
        context, warnings = describe_survey_context(survey, humanize_schema_data, samples)
        if samples is not None:
            from edsl.coop.coop_humanize_schema import resolve_review_answer

            reviews = {
                name: resolve_review_answer(entry["preselect_from"], samples, survey[name].question_options)
                for name, entry in (humanize_schema_data.get("questions") or {}).items()
                if isinstance(entry, dict) and entry.get("preselect_from") and name in survey.question_names
            }
            if reviews:
                context["review_answers"] = reviews
        layout = describe_humanize_layout(survey, humanize_schema_data)
        _check_expected_pages(layout, expect_page_count, page_specs)
        if assistant_pages:
            context["assistant_page_checks"] = _check_assistant_pages(layout, assistant_pages, schema_warnings)
        if wording_cases is not None:
            from .humanize_wording import check_wording

            context["wording"] = check_wording(
                survey, humanize_schema_data, wording_cases, wording_csv,
                [survey_path, schema_path] if schema_path is not None else [survey_path]
            )
        output({"valid": True, **context, "layout": layout}, warnings=[*schema_warnings, *warnings])
    except SystemExit:
        raise
    except Exception as e:
        error(
            "VALIDATION_ERROR",
            str(e),
            suggestion="Check that the schema matches the survey questions and supported humanize options.",
            exit_code=EXIT_VALIDATION,
        )


def _check_assistant_pages(layout, assistant_pages, schema_warnings):
    """Compare the effective local screen policy with the researcher's protocol."""
    checks = []
    for number, chat, context in assistant_pages:
        page = layout["pages"][number - 1] if number <= len(layout["pages"]) else None
        assistant = page.get("assistant") if page is not None else None
        expected = {"chat": chat == "shown", "context": context == "included"}
        actual = {key: assistant[key] for key in expected} if assistant else None
        checks.append({
            "page": number, "group": page["group"] if page else None,
            "expected": expected, "actual": actual, "matches": actual == expected,
        })
    if any(not check["matches"] for check in checks):
        error(
            "VALIDATION_ERROR",
            "The configured assistant pages do not match the requested protocol.",
            "Check the page number, whether the assistant is enabled, and chat/context "
            "overrides for all items sharing the page.",
            EXIT_VALIDATION,
            details=[{"page_count": layout["page_count"], "assistant_enabled": layout["assistant"]["enabled"],
                      "assistant_page_checks": checks, "schema_warnings": schema_warnings}],
        )
    return checks


def _check_expected_pages(layout, page_count, page_specs):
    """Compare page boundaries after schema validation and before emitting success."""
    if page_count is None and not page_specs:
        return
    expected = []
    for spec in page_specs:
        names = [part.strip() for part in spec.split(",")] if spec.strip() else []
        if "" in names:
            error(
                "USAGE_ERROR",
                "Empty question name inside --expect-page.",
                "Use comma-separated names, or an empty string for an instruction-only page.",
                EXIT_USAGE,
            )
        expected.append(names)
    if expected and page_count is not None and len(expected) != page_count:
        error(
            "USAGE_ERROR",
            "--expect-page-count differs from the number of --expect-page flags.",
            "Supply one --expect-page per page in the complete layout.",
            EXIT_USAGE,
        )
    actual = [page["question_names"] for page in layout["pages"]]
    count = len(expected) if expected else page_count
    if count == len(actual) and (not expected or expected == actual):
        return
    details = {
        "expected_page_count": count,
        "actual_page_count": len(actual),
        "presentation": layout["presentation"],
        "actual_pages": actual,
    }
    message = f"Expected {count} pages, found {len(actual)}."
    if expected:
        for index, (wanted, found) in enumerate(zip_longest(expected, actual), start=1):
            if wanted != found:
                details.update(
                    page=index, expected_questions=wanted, actual_questions=found
                )
                message = f"The saved layout first differs from the expected layout on page {index}."
                break
    error(
        "VALIDATION_ERROR",
        message,
        "Check group boundaries with 'ep surveys set-groups --help' and the schema's presentation setting.",
        EXIT_VALIDATION,
        details=[details],
    )


def register(humanize: click.Group) -> None:
    from .conversation import conversation
    from .humanize_contacts import check_contacts
    from .paper import PAGE_SIZE, collection_options, paper, set_print_defaults

    humanize.add_command(paper)
    humanize.add_command(conversation)

    humanize.add_command(check_contacts)

    @humanize.group("schema", invoke_without_command=True)
    @click.pass_context
    def humanize_schema(ctx):
        """Create, validate, and apply humanize schemas.

        \b
        Examples:
          ep humanize schema create --survey survey.ep --optional feedback --output humanize.json
          ep humanize schema create --survey survey.ep --base-schema approved.json --optional feedback -o revised.json
          ep humanize schema validate --survey survey.ep --schema humanize.json
          ep humanize schema get <uuid> --out humanize.json
          ep humanize schema set <uuid> --format rating=dropdown --comment rating="Why?"
        """
        if ctx.invoked_subcommand is None:
            output({
                "commands": ["create", "validate", "get", "patch", "set"],
                "help": "Use 'ep humanize schema <command> --help' for details.",
            })


    @humanize.group("css", invoke_without_command=True)
    @click.pass_context
    def humanize_css(ctx):
        """Manage survey CSS. For a horizontal radio scale, use schema create --inline-options QUESTION.

        Style question wording with .edsl-question-text and choice labels with
        .edsl-option-label. For the available selectors, run ep skills show
        edsl-human-survey-css.

        For local settings, use ep humanize schema create --survey survey.ep
        --base-schema approved.json --append-css designer.css -o pilot.json.
        """
        if ctx.invoked_subcommand is None:
            output({
                "commands": ["patch"],
                "help": "Use ep humanize css patch for a deployed survey, or ep humanize schema create for a local stylesheet. Use --inline-options QUESTION for a horizontal, wrapping radio layout.",
            })


    @humanize.group("assets", invoke_without_command=True)
    @click.pass_context
    def humanize_assets(ctx):
        """Manage the image library your surveys' branding draws from.

        \b
        Examples:
          ep humanize assets upload lab_logo.png
          ep humanize assets list
          ep humanize assets get <asset-uuid> -o logo.png
        """
        if ctx.invoked_subcommand is None:
            output({
                "commands": ["upload", "list", "get", "delete"],
                "help": "Use 'ep humanize assets <command> --help' for details.",
            })


    @humanize.group("schedules", invoke_without_command=True)
    @click.pass_context
    def humanize_schedules(ctx):
        """Manage human survey delivery schedules."""
        if ctx.invoked_subcommand is None:
            output({
                "commands": [
                    "list", "get", "create-one-time", "create-cron",
                    "update-one-time", "update-cron", "activate", "deactivate",
                    "delete", "route-add", "route-delete", "route-patch-respondent-email",
                ],
                "help": "Use 'ep humanize schedules <command> --help' for details.",
            })


    @humanize.group("deliveries", invoke_without_command=True)
    @click.pass_context
    def humanize_deliveries(ctx):
        """Manage human survey deliveries."""
        if ctx.invoked_subcommand is None:
            output({
                "commands": ["list", "create", "get", "tasks", "task", "wait"],
                "help": "Use 'ep humanize deliveries <command> --help' for details.",
            })


    @humanize.group("callbacks", invoke_without_command=True)
    @click.pass_context
    def humanize_callbacks(ctx):
        """Manage human survey callbacks."""
        if ctx.invoked_subcommand is None:
            output({
                "commands": [
                    "list", "create", "get", "patch", "activate", "deactivate",
                    "delete", "route-add", "route-delete", "route-patch-respondent-email",
                ],
                "help": "Use 'ep humanize callbacks <command> --help' for details.",
            })


    @humanize.group("agent-list", invoke_without_command=True)
    @click.pass_context
    def humanize_agent_list(ctx):
        """Manage a human survey agent list config."""
        if ctx.invoked_subcommand is None:
            output({
                "commands": ["get", "patch"],
                "help": f"Use 'ep humanize {ctx.info_name} <command> --help' for details.",
            })

    humanize.add_command(humanize_agent_list, "persona-list")

    @humanize.group("agent-access", invoke_without_command=True)
    @click.pass_context
    def humanize_agent_access(ctx):
        """Manage whether AI agents may take a human survey through its agent link."""
        if ctx.invoked_subcommand is None:
            output({
                "commands": ["get", "patch"],
                "help": "Use 'ep humanize agent-access <command> --help' for details.",
            })


    @humanize.group("prolific", invoke_without_command=True)
    @click.pass_context
    def humanize_prolific(ctx):
        """Manage Prolific studies for human surveys."""
        if ctx.invoked_subcommand is None:
            output({
                "commands": [
                    "filters", "cost", "settings", "create", "list", "get", "update",
                    "preflight", "publish", "pause", "resume", "stop", "delete", "responses",
                    "demographics",
                ],
                "help": "Use 'ep humanize prolific <command> --help' for details.",
            })


    # ---------------------------------------------------------------------------
    # ep humanize
    # ---------------------------------------------------------------------------

    @humanize.command("list")
    @click.option("--query", "-q", default=None, help="Search by name or UUID.")
    @click.option("--page", default=1, type=int, help="Page number.")
    @click.option("--page_size", default=10, type=int, help="Results per page (max 100).")
    @click.option("--sort_ascending", is_flag=True, default=False, help="Sort oldest first.")
    def humanize_list(query, page, page_size, sort_ascending):
        """List human surveys."""
        try:
            from edsl.coop import Coop

            result = Coop().list_human_surveys(
                page=page,
                page_size=page_size,
                search_query=query,
                sort_ascending=sort_ascending,
            )
            surveys = result.get("human_surveys", [])
            output({
                **jsonable(result),
                "page": page,
                "page_size": result.get("page_size", page_size),
                "returned_count": len(surveys),
                "query": query,
                "sort_ascending": sort_ascending,
            })
        except SystemExit:
            raise
        except Exception as e:
            error(
                "HUMANIZE_ERROR",
                str(e),
                suggestion="Check your Expected Parrot API key and list filters.",
                exit_code=EXIT_REMOTE,
            )


    @humanize_prolific.command("filters")
    def humanize_prolific_filters():
        """List supported Prolific filters."""
        try:
            from edsl.coop import Coop

            filters = Coop().list_prolific_filters()
            output(
                {
                    "object_type": type(filters).__name__,
                    "filter_count": len(filters),
                    "filters": [jsonable(f.to_dict(add_edsl_version=False)) for f in filters],
                }
            )
        except SystemExit:
            raise
        except Exception as e:
            error("HUMANIZE_ERROR", str(e), exit_code=EXIT_REMOTE)


    @humanize_prolific.command("cost")
    @click.option("--participant_payment_cents", required=True, type=int, help="Reward per participant in cents.")
    @click.option("--num_participants", required=True, type=int, help="Number of participants.")
    @click.option("--estimated_completion_time_minutes", required=True, type=int, help="Estimated completion time in minutes.")
    def humanize_prolific_cost(participant_payment_cents, num_participants, estimated_completion_time_minutes):
        """Estimate Prolific study cost."""
        try:
            from edsl.coop import Coop

            output(jsonable(Coop().calculate_prolific_study_cost(
                participant_payment_cents=participant_payment_cents,
                num_participants=num_participants,
                estimated_completion_time_minutes=estimated_completion_time_minutes,
            )))
        except SystemExit:
            raise
        except Exception as e:
            error("HUMANIZE_ERROR", str(e), exit_code=EXIT_REMOTE)


    @humanize_prolific.command("settings")
    def humanize_prolific_settings():
        """Show whose Prolific account new studies run on, and the participant limit."""
        try:
            from edsl.coop import Coop

            output(jsonable(Coop().get_prolific_study_settings()))
        except SystemExit:
            raise
        except Exception as e:
            error("HUMANIZE_ERROR", str(e), exit_code=EXIT_REMOTE)


    @humanize_prolific.command("create")
    @click.argument("human_survey_uuid")
    @click.option("--config", "config_path", required=True, type=click.Path(exists=True), help="Prolific study config JSON.")
    def humanize_prolific_create(human_survey_uuid, config_path):
        """Create a Prolific study for a human survey."""
        try:
            from edsl.coop import Coop

            config = _read_json_or_gzip(config_path)
            if not isinstance(config, dict):
                error("USAGE_ERROR", "Prolific config must be a JSON object.", exit_code=EXIT_USAGE)
            output(jsonable(Coop().create_prolific_study(human_survey_uuid, **config)))
        except SystemExit:
            raise
        except Exception as e:
            error("HUMANIZE_ERROR", str(e), exit_code=EXIT_REMOTE)


    @humanize_prolific.command("list")
    @click.argument("human_survey_uuid")
    def humanize_prolific_list(human_survey_uuid):
        """List Prolific studies linked to a human survey."""
        try:
            from edsl.coop import Coop

            studies = Coop().list_prolific_studies(human_survey_uuid)
            output({
                "human_survey_uuid": human_survey_uuid,
                "studies": jsonable(studies),
                "returned_count": len(studies),
            })
        except SystemExit:
            raise
        except Exception as e:
            error("HUMANIZE_ERROR", str(e), exit_code=EXIT_REMOTE)


    @humanize_prolific.command("get")
    @click.argument("human_survey_uuid")
    @click.argument("study_id")
    def humanize_prolific_get(human_survey_uuid, study_id):
        """Get Prolific study details."""
        try:
            from edsl.coop import Coop

            output(jsonable(Coop().get_prolific_study(human_survey_uuid, study_id)))
        except SystemExit:
            raise
        except Exception as e:
            error("HUMANIZE_ERROR", str(e), exit_code=EXIT_REMOTE)


    @humanize_prolific.command("update")
    @click.argument("human_survey_uuid")
    @click.argument("study_id")
    @click.option(
        "--config",
        "config_path",
        required=True,
        type=click.Path(exists=True),
        help="JSON object with fields to update.",
    )
    def humanize_prolific_update(human_survey_uuid, study_id, config_path):
        """Update Prolific study fields from a JSON object."""
        try:
            from edsl.coop import Coop

            config = _read_json_or_gzip(config_path)
            if not isinstance(config, dict):
                error(
                    "USAGE_ERROR",
                    "Prolific update config must be a JSON object.",
                    exit_code=EXIT_USAGE,
                )
            if not config:
                error(
                    "USAGE_ERROR",
                    "Provide at least one field to update.",
                    exit_code=EXIT_USAGE,
                )
            allowed_fields = {
                "name",
                "description",
                "num_participants",
                "estimated_completion_time_minutes",
                "participant_payment_cents",
                "device_compatibility",
                "peripheral_requirements",
                "filters",
                "approval_mode",
            }
            unknown_fields = sorted(set(config) - allowed_fields)
            if unknown_fields:
                error(
                    "USAGE_ERROR",
                    "Unsupported Prolific study update field(s): "
                    + ", ".join(unknown_fields),
                    suggestion="Check the update command documentation for supported fields.",
                    exit_code=EXIT_USAGE,
                )
            updated = Coop().update_prolific_study(
                human_survey_uuid, study_id, **config
            )
            output(jsonable(updated))
        except SystemExit:
            raise
        except Exception as e:
            error("HUMANIZE_ERROR", str(e), exit_code=EXIT_REMOTE)


    @humanize_prolific.command("pause")
    @click.argument("human_survey_uuid")
    @click.argument("study_id")
    def humanize_prolific_pause(human_survey_uuid, study_id):
        """Pause recruitment for a Prolific study."""
        try:
            from edsl.coop import Coop

            output(jsonable(Coop().pause_prolific_study(human_survey_uuid, study_id)))
        except SystemExit:
            raise
        except Exception as e:
            error("HUMANIZE_ERROR", str(e), exit_code=EXIT_REMOTE)


    @humanize_prolific.command("resume")
    @click.argument("human_survey_uuid")
    @click.argument("study_id")
    def humanize_prolific_resume(human_survey_uuid, study_id):
        """Resume a paused Prolific study."""
        try:
            from edsl.coop import Coop

            output(jsonable(Coop().resume_prolific_study(human_survey_uuid, study_id)))
        except SystemExit:
            raise
        except Exception as e:
            error("HUMANIZE_ERROR", str(e), exit_code=EXIT_REMOTE)


    @humanize_prolific.command("stop")
    @click.argument("human_survey_uuid")
    @click.argument("study_id")
    @click.option(
        "--yes", is_flag=True, default=False, help="Confirm permanently stopping the study."
    )
    def humanize_prolific_stop(human_survey_uuid, study_id, yes):
        """Permanently stop a Prolific study; it cannot be resumed."""
        if not yes:
            error(
                "CONFIRMATION_REQUIRED",
                "Permanently stopping a Prolific study requires --yes.",
                suggestion="Re-run with --yes if you intend to end this study permanently.",
                exit_code=EXIT_USAGE,
            )
        try:
            from edsl.coop import Coop

            output(jsonable(Coop().stop_prolific_study(human_survey_uuid, study_id)))
        except SystemExit:
            raise
        except Exception as e:
            error("HUMANIZE_ERROR", str(e), exit_code=EXIT_REMOTE)


    @humanize_prolific.command("delete")
    @click.argument("human_survey_uuid")
    @click.argument("study_id")
    @click.option(
        "--yes", is_flag=True, default=False, help="Confirm deleting the draft study."
    )
    def humanize_prolific_delete(human_survey_uuid, study_id, yes):
        """Delete an unpublished Prolific draft study."""
        if not yes:
            error(
                "CONFIRMATION_REQUIRED",
                "Deleting a Prolific study requires --yes.",
                suggestion="Re-run with --yes if you intend to delete this draft study.",
                exit_code=EXIT_USAGE,
            )
        try:
            from edsl.coop import Coop

            output(jsonable(Coop().delete_prolific_study(human_survey_uuid, study_id)))
        except SystemExit:
            raise
        except Exception as e:
            error("HUMANIZE_ERROR", str(e), exit_code=EXIT_REMOTE)


    @humanize_prolific.command("preflight")
    @click.argument("human_survey_uuid")
    @click.argument("study_id")
    @click.option("--survey", "survey_path", type=click.Path(exists=True), help="Expected saved Survey; compare with the deployed survey.")
    @click.option("--require-question", multiple=True, help="Required deployed question name; repeat as needed.")
    @click.option("--required-credits", type=float, help="All-in credits including any AI reserve; defaults to recruitment only.")
    def humanize_prolific_preflight(human_survey_uuid, study_id, survey_path, require_question, required_credits):
        """Check a draft's deployed content and balance without publishing."""
        try:
            from edsl.coop import Coop
            from edsl import Survey

            check = Coop().preflight_prolific_study(
                human_survey_uuid, study_id,
                expected_survey=Survey.load(survey_path) if survey_path else None,
                required_questions=list(require_question), required_credits=required_credits,
            )
            output(jsonable(check))
            if not check["ready"]:
                raise SystemExit(EXIT_VALIDATION)
        except SystemExit:
            raise
        except Exception as e:
            error("HUMANIZE_ERROR", str(e), exit_code=EXIT_REMOTE)

    @humanize_prolific.command("publish")
    @click.argument("human_survey_uuid")
    @click.argument("study_id")
    @click.option("--survey", "survey_path", type=click.Path(exists=True), help="Expected saved Survey; compare with the deployed survey.")
    @click.option("--require-question", multiple=True, help="Required deployed question name; repeat as needed.")
    @click.option("--required-credits", type=float, help="All-in credits including any AI reserve; defaults to recruitment only.")
    def humanize_prolific_publish(human_survey_uuid, study_id, survey_path, require_question, required_credits):
        """Publish an authorized Prolific study after fresh preflight checks."""
        try:
            from edsl.coop import Coop
            from edsl import Survey

            options = {}
            if survey_path:
                options["expected_survey"] = Survey.load(survey_path)
            if require_question:
                options["required_questions"] = list(require_question)
            if required_credits is not None:
                options["required_credits"] = required_credits
            output(jsonable(Coop().publish_prolific_study(human_survey_uuid, study_id, **options)))
        except SystemExit:
            raise
        except Exception as e:
            error("HUMANIZE_ERROR", str(e), exit_code=EXIT_REMOTE)


    @humanize_prolific.command("responses")
    @click.argument("human_survey_uuid")
    @click.argument("study_id")
    @click.option("--output", "-o", "output_path", default=None, help="Save responses to .ep, .json, or .json.gz.")
    def humanize_prolific_responses(human_survey_uuid, study_id, output_path):
        """Fetch Prolific study responses."""
        try:
            from edsl.coop import Coop

            response_obj = Coop().get_prolific_study_responses(human_survey_uuid, study_id)
            data = {
                "human_survey_uuid": human_survey_uuid,
                "study_id": study_id,
                "object_type": type(response_obj).__name__,
                "result_count": len(response_obj) if hasattr(response_obj, "__len__") else None,
            }
            if output_path:
                data["saved"] = _save_edsl_object(response_obj, output_path)
            else:
                data["next_step"] = (
                    f"Use 'ep humanize prolific responses {human_survey_uuid} {study_id} "
                    "--output responses.ep' to save the response data."
                )
            output(data)
        except SystemExit:
            raise
        except Exception as e:
            error("HUMANIZE_ERROR", str(e), exit_code=EXIT_REMOTE)


    @humanize_prolific.command("demographics")
    @click.argument("human_survey_uuid")
    @click.argument("study_id")
    @click.option("--output", "-o", "output_path", default=None, help="Save the demographics CSV to this path.")
    def humanize_prolific_demographics(human_survey_uuid, study_id, output_path):
        """Fetch Prolific participants' demographics as a CSV (survey owner only).

        One row per submission; join to the responses on "Submission id", which
        matches each result's prolific_submission_id trait.
        """
        try:
            import csv
            import io

            from edsl.coop import Coop

            csv_text = Coop().get_prolific_study_demographics(
                human_survey_uuid, study_id, save_path=output_path
            )
            rows = list(csv.reader(io.StringIO(csv_text)))
            data = {
                "human_survey_uuid": human_survey_uuid,
                "study_id": study_id,
                "participant_count": max(len(rows) - 1, 0),
                "columns": rows[0] if rows else [],
            }
            if output_path:
                data["saved"] = {"path": str(Path(output_path)), "format": "csv"}
            else:
                data["next_step"] = (
                    f"Use 'ep humanize prolific demographics {human_survey_uuid} {study_id} "
                    "--output demographics.csv' to save the demographics."
                )
            output(data)
        except SystemExit:
            raise
        except Exception as e:
            error("HUMANIZE_ERROR", str(e), exit_code=EXIT_REMOTE)


    @humanize.command("status")
    @click.argument("human_survey_uuid")
    def humanize_status(human_survey_uuid):
        """Get human survey status and metadata."""
        try:
            from edsl.coop import Coop

            coop = Coop()
            data = jsonable(coop.get_human_survey(human_survey_uuid))
            if data.get("agent_list_uuid") is None:
                try:
                    agent_list_data = coop.get_human_survey_agent_list(human_survey_uuid)
                    agent_list_config = agent_list_data.get("agent_list_config")
                    if agent_list_config:
                        data["agent_list_uuid"] = agent_list_config.get("uuid")
                        data["agent_list_config"] = agent_list_config
                except Exception:
                    pass
            output(data)
        except SystemExit:
            raise
        except Exception as e:
            error(
                "HUMANIZE_ERROR",
                str(e),
                suggestion="Check the human survey UUID and Expected Parrot API key.",
                exit_code=EXIT_REMOTE,
            )


    @humanize.command("field-link")
    @click.argument("human_survey_uuid", type=click.UUID)
    def humanize_field_link(human_survey_uuid):
        """Get an offline fieldworker link for an existing Humanize survey."""
        from edsl.coop import Coop
        from edsl.coop.exceptions import CoopServerResponseError

        try:
            data = Coop(interactive=False).create_human_survey_field_link(human_survey_uuid)
        except CoopServerResponseError as exc:
            code, exit_code = {
                401: ("AUTH_ERROR", EXIT_AUTH),
                403: ("AUTH_ERROR", EXIT_AUTH),
                404: ("NOT_FOUND", EXIT_NOT_FOUND),
                422: ("VALIDATION_ERROR", EXIT_VALIDATION),
            }.get(exc.status_code, ("REMOTE_ERROR", EXIT_REMOTE))
            error(code, str(exc), exit_code=exit_code)
        except Exception as exc:
            error("REMOTE_ERROR", str(exc), exit_code=EXIT_REMOTE)
        data["commands"] = {"results": f"ep humanize responses {human_survey_uuid} --output responses.ep"}
        output(data)


    @humanize.command("pause")
    @click.argument("human_survey_uuid")
    def humanize_pause(human_survey_uuid):
        """Pause response collection: new respondents are told the survey is closed."""
        try:
            from edsl.coop import Coop

            output(jsonable(Coop().pause_human_survey(human_survey_uuid)))
        except SystemExit:
            raise
        except Exception as e:
            error(
                "HUMANIZE_ERROR",
                str(e),
                suggestion="Check the human survey UUID and that you own the survey.",
                exit_code=EXIT_REMOTE,
            )


    @humanize.command("resume")
    @click.argument("human_survey_uuid")
    def humanize_resume(human_survey_uuid):
        """Resume response collection for a paused human survey."""
        try:
            from edsl.coop import Coop

            output(jsonable(Coop().resume_human_survey(human_survey_uuid)))
        except SystemExit:
            raise
        except Exception as e:
            error(
                "HUMANIZE_ERROR",
                str(e),
                suggestion="Check the human survey UUID and that you own the survey.",
                exit_code=EXIT_REMOTE,
            )


    @humanize.command("serve-local")
    @click.argument("survey_path", type=click.Path(exists=True))
    @click.option("--schema", "schema_path", type=click.Path(exists=True, dir_okay=False), help="Humanize schema JSON, e.g. from 'ep humanize schema create'.")
    @click.option("--javascript", "javascript_specs", multiple=True, help="QUESTION:HOOK=FILE, e.g. game:question.ready=game.js. Read again for each new respondent, so edits need no restart. Repeat for more questions.")
    @click.option("--optional", "optional_questions", multiple=True, metavar="QUESTION", help="Let respondents skip this question. Repeat for more.")
    @click.option("--output", "output_dir", type=click.Path(file_okay=False), default=None, help="Folder for state, responses.jsonl and events.jsonl. Default: <survey>-local next to the survey.")
    @click.option("--fresh-state", is_flag=True, help="Delete this survey's local shared state before starting.")
    @click.option("--port", type=click.IntRange(0, 65535), default=0, help="Local port. Default picks a free port.")
    @click.option("--no-browser", is_flag=True, help="Print the URL without opening a browser.")
    @click.option("--state", "state_specs", multiple=True, metavar="PATH[@REF]", help="SharedStateMap .ep package (optionally at a commit, tag or branch) or JSON. Replaces the definition for the survey's steps with the same state_id. Repeat for more.")
    @click.option("--check", is_flag=True, help="Don't serve interactively: visit every page in headless Chromium, report hook errors, blocked code and ep.log problems, screenshot each page, and exit (non-zero status on problems).")
    @click.option("--respondents", type=click.IntRange(1, 50), default=1, help="With --check: how many respondents, advancing in turns so they share state.")
    @click.option("--answers", "answers_path", type=click.Path(exists=True, dir_okay=False), help="With --check or --compare-hosted: JSON {question: value} or {question: [value per respondent]}. Other questions get simulated answers.")
    @click.option("--compare-hosted", "hosted_url", metavar="URL", help="Don't serve interactively: walk this survey's hosted preview link and the local page with the same answers, and report how each page differs (layout, ep.log events, console errors). Screenshots both. Non-zero status when they differ.")
    @click.option("--export-results", is_flag=True, help="Don't serve: build results.ep from the output folder's completed responses and exit.")
    def humanize_serve_local(survey_path, schema_path, javascript_specs, optional_questions, output_dir, fresh_state, port, no_browser, state_specs, check, respondents, answers_path, hosted_url, export_results):
        """Run a human survey on this computer, with its scripts and shared state.

        Opens the survey in a local browser page that uses Expected Parrot's
        respondent renderer. question.ready hooks run with ep.log, shared-state
        reads and writes go to local SQLite files that persist between runs,
        and responses and events are written as JSON Lines in the same shape
        'ep humanize events' downloads. A side panel shows events, payload size,
        shared state and answers as you go. Nothing is sent to Expected Parrot.

        Runway previews don't run scripts; use this to test them before deploying.

        \b
        Examples:
          ep humanize serve-local survey.ep --schema humanize.json
          ep humanize serve-local survey.ep --javascript game:question.ready=game.js --optional comments
          ep humanize serve-local survey.ep --schema humanize.json --fresh-state --output runs/pilot
          ep humanize serve-local survey.ep --output runs/pilot --export-results
          ep humanize serve-local survey.ep --schema humanize.json --state board.ep@v2 --fresh-state
          ep humanize serve-local survey.ep --schema humanize.json --check --respondents 3

        On Ctrl-C, completed responses are saved as Results in results.ep in the
        output folder, with agent.response_uuid and the local shared-state
        history, so 'ep results' commands (state, event-summary, sql) work on them.
        """
        import time

        from edsl.humanize_local.session import LocalHumanizeRun, LocalRunError

        survey = _load_survey_object(survey_path, local=True)

        def load_schema():
            loaded = _read_json_or_gzip(schema_path) if schema_path else {}
            if not isinstance(loaded, dict):
                raise ValueError("--schema must contain a JSON object.")
            for name in optional_questions:
                loaded.setdefault("questions", {}).setdefault(name, {})["optional"] = True
            return loaded

        try:
            schema = load_schema()
        except ValueError as exc:
            error("VALIDATION_ERROR", str(exc), exit_code=EXIT_VALIDATION)
        script_files: dict[str, dict[str, str]] = {}
        for spec in javascript_specs:
            question, _, rest = spec.partition(":")
            event, _, file_name = rest.partition("=")
            if not (question and event and file_name):
                error("USAGE_ERROR", f"--javascript {spec!r} isn't QUESTION:HOOK=FILE.",
                      suggestion="For example: --javascript game:question.ready=game.js", exit_code=EXIT_USAGE)
            if not Path(file_name).is_file():
                error("FILE_NOT_FOUND", f"No script file {file_name}.", exit_code=EXIT_NOT_FOUND)
            script_files.setdefault(question, {})[event] = file_name
        state_maps = []
        for spec in state_specs:
            from edsl.sharedstate import SharedStateMap

            path_text, ref = spec, None
            if "@" in spec and spec.rsplit("@", 1)[0].endswith(".ep"):
                path_text, ref = spec.rsplit("@", 1)
            if not Path(path_text).exists():
                error("FILE_NOT_FOUND", f"No state file {path_text}.", exit_code=EXIT_NOT_FOUND)
            try:
                if path_text.endswith(".ep"):
                    state_maps.append(SharedStateMap.git.load(path_text, ref=ref or "HEAD", sync_coop=False))
                else:
                    state_maps.append(SharedStateMap.from_dict(_read_json_or_gzip(path_text)))
            except Exception as exc:
                error("VALIDATION_ERROR", f"Could not load a SharedStateMap from {spec}: {exc}",
                      suggestion="Make one with 'ep state create --machine <machine.json> --state-id <id> --save <path>.ep'.",
                      exit_code=EXIT_VALIDATION)
        survey_file = Path(survey_path)
        folder = Path(output_dir) if output_dir else survey_file.with_name(
            Path(survey_file.name.removesuffix(".gz")).stem + "-local"
        )
        if check and hosted_url:
            error("USAGE_ERROR", "Choose --check or --compare-hosted, not both.", exit_code=EXIT_USAGE)
        if (check or hosted_url) and not output_dir:
            # Checks get their own fresh state, apart from interactive runs.
            folder, fresh_state = folder / ("check" if check else "compare"), True
        try:
            run = LocalHumanizeRun(survey, schema, output_dir=folder, fresh_state=fresh_state,
                                   script_files=script_files, state_maps=state_maps)
        except (LocalRunError, ValueError) as exc:
            error("VALIDATION_ERROR", str(exc), exit_code=EXIT_VALIDATION)
        # However this command ends, let another run use the folder.
        click.get_current_context().call_on_close(run.close)
        if hosted_url:
            from edsl.humanize_local.check import CheckUnavailable
            from edsl.humanize_local.compare import compare
            from edsl.humanize_local.server import serve

            answers = _read_json_or_gzip(answers_path) if answers_path else {}
            if not isinstance(answers, dict):
                error("VALIDATION_ERROR", "--answers must contain a JSON object.", exit_code=EXIT_VALIDATION)
            try:
                server = serve(run, port=port, open_browser=False)
            except Exception as exc:
                error("RENDERER_UNAVAILABLE", f"Could not start the local survey: {exc}", exit_code=EXIT_ERROR)
            try:
                report = compare(run.survey, server.url, hosted_url, answers=answers,
                                 screenshots=folder / "screenshots",
                                 reads_state=set(run.survey._state_reads), run=run)
            except CheckUnavailable as exc:
                error("CHECK_UNAVAILABLE", str(exc), exit_code=EXIT_ERROR)
            finally:
                server.shutdown()
            report["output_dir"] = str(folder)
            (folder / "compare.json").write_text(json.dumps(report, indent=2))
            output(report, warnings=run.not_shown() + report.pop("notes"))
            if not report["same"]:
                sys.exit(EXIT_VALIDATION)
            return
        if check:
            from edsl.humanize_local.check import CheckUnavailable, run_check
            from edsl.humanize_local.server import serve

            answers = _read_json_or_gzip(answers_path) if answers_path else {}
            if not isinstance(answers, dict):
                error("VALIDATION_ERROR", "--answers must contain a JSON object.", exit_code=EXIT_VALIDATION)
            try:
                server = serve(run, port=port, open_browser=False)
            except Exception as exc:
                error("RENDERER_UNAVAILABLE", f"Could not start the local survey: {exc}", exit_code=EXIT_ERROR)
            try:
                report = run_check(run, server.url, respondents=respondents, answers=answers,
                                   screenshots=folder / "screenshots")
            except CheckUnavailable as exc:
                error("CHECK_UNAVAILABLE", str(exc), exit_code=EXIT_ERROR)
            finally:
                server.shutdown()
            report["output_dir"] = str(folder)
            output(report, warnings=report.pop("warnings"))
            if not report["ok"]:
                sys.exit(EXIT_VALIDATION)
            return
        if export_results:
            try:
                output({"results": run.save_results()})
            except LocalRunError as exc:
                error("NO_RESPONSES", str(exc),
                      suggestion="Complete a response with 'ep humanize serve-local' first.", exit_code=EXIT_NOT_FOUND)
            return
        try:
            from edsl.humanize_local.server import Watcher, serve

            watcher = Watcher(
                run, survey=survey_path, schema=schema_path, load_schema=load_schema,
                scripts=[f for events in script_files.values() for f in events.values()],
            )
            server = serve(run, port=port, open_browser=not no_browser, watcher=watcher)
        except Exception as exc:
            error("RENDERER_UNAVAILABLE", f"Could not start the local survey: {exc}",
                  suggestion="The first run downloads Expected Parrot's respondent renderer; connect once, then it's cached.",
                  exit_code=EXIT_ERROR)
        output({"url": server.url, **run.describe(),
                "stop": "Press Ctrl-C to stop; completed responses are then saved to results.ep."},
               warnings=run.not_shown())
        sys.stdout.flush()  # the command keeps running; callers read the URL now
        import signal

        def _stop(signum, frame):
            raise KeyboardInterrupt

        signal.signal(signal.SIGTERM, _stop)  # stop the same way as Ctrl-C
        # A script's background job starts with Ctrl-C ignored.
        signal.signal(signal.SIGINT, _stop)
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            server.shutdown()
            try:
                saved = run.save_results()
                click.echo(json.dumps({"status": "ok", "data": {"stopped": True, "results": saved}}, indent=2))
            except LocalRunError:
                click.echo(json.dumps({"status": "ok", "data": {"stopped": True, "results": None}}, indent=2))

    @humanize.command("preview")
    @click.option("--survey", "survey_path", required=True, type=click.Path(exists=True), help="Survey .ep, JSON, or package directory.")
    @click.option("--schema", "schema_path", default=None, type=click.Path(exists=True), help="Humanize schema JSON.")
    def humanize_preview(survey_path, schema_path):
        """Create a human survey preview URL."""
        try:
            from edsl.coop import Coop

            survey = _load_survey_object(survey_path)
            humanize_schema_data = _read_json_or_gzip(schema_path) if schema_path else None
            preview_url = Coop().get_survey_preview_url(
                survey,
                humanize_schema=humanize_schema_data,
            )
            output({"preview_url": preview_url})
        except SystemExit:
            raise
        except Exception as e:
            error(
                "HUMANIZE_ERROR",
                str(e),
                suggestion="Check the survey path, schema, and Expected Parrot API key.",
                exit_code=EXIT_REMOTE,
            )


    @humanize_schema.command("validate")
    @click.option("--survey", "survey_path", required=True, type=click.Path(exists=True), help="Survey .ep, JSON, or package directory.")
    @click.option("--schema", "schema_path", required=True, type=click.Path(exists=True), help="Humanize schema JSON.")
    @click.option("--answers", help="Sample answers as JSON or a file. Preview review answers, question wording and interview guides for all branches. Use surveys check-paths for routing.")
    @click.option("--expect-page-count", type=click.IntRange(min=0), help="Require this many configured pages before routing.")
    @click.option("--expect-page", "page_specs", multiple=True, metavar="Q1,Q2",
                  help="Require these question names in order. Repeat once for every page. Use '' for an instruction-only page.")
    @click.option("--expect-assistant-page", "assistant_pages", multiple=True,
                  type=(click.IntRange(min=1), click.Choice(["shown", "hidden"]), click.Choice(["included", "excluded"])),
                  metavar="PAGE CHAT CONTEXT", help="Require an enabled helper and the specified settings on a one-based configured page. Example: --expect-assistant-page 2 hidden excluded. Repeat for more pages.")
    @click.option("--wording-cases", type=click.Path(exists=True, dir_okay=False, path_type=Path),
                  help='Check exact local text for JSON cases with name, answers, and expected (question name to approved text).')
    @click.option("--wording-csv", type=click.Path(dir_okay=False, path_type=Path),
                  help="Write every wording comparison, including mismatches, to a CSV.")
    def humanize_schema_validate(survey_path, schema_path, answers, expect_page_count, page_specs,
                                 assistant_pages, wording_cases, wording_csv):
        """Validate the web layout, chat availability and later context per page, and interview settings."""
        validate_local_schema(
            survey_path, schema_path, answers=answers, expect_page_count=expect_page_count,
            page_specs=page_specs, assistant_pages=assistant_pages, wording_cases=wording_cases, wording_csv=wording_csv,
        )


    @humanize_schema.command("create")
    @click.option("--survey", "survey_path", required=True, type=click.Path(exists=True), help="Survey .ep, JSON, or package directory.")
    @click.option("--base-schema", "base_path", type=click.Path(exists=True, dir_okay=False), help="Start with this local Humanize JSON or JSON.gz and apply the requested changes.")
    @click.option("--output", "-o", "output_path", default=None, help="Write schema JSON to this path. Use a .json.gz suffix for gzip. Omit to return it in the JSON envelope.")
    @click.option("--presentation", type=click.Choice(["question", "group"]), help="Display one question or one question group per page.")
    @click.option("--optional", "optional_questions", multiple=True, help="Question to mark optional. Repeat or use 'all'.")
    @click.option("--required", "required_questions", multiple=True, help="Question to mark required. Repeat or use 'all'.")
    @click.option("--format", "format_specs", multiple=True, help="QUESTION=radio|dropdown|stars|input|thermometer|gauge. Repeat for multiple questions.")
    @click.option("--slider", "slider_specs", multiple=True, help="QUESTION:MIN:MAX:STEP numerical slider config. With --format thermometer or gauge, sets that format's bounds.")
    @click.option("--comment", "comment_specs", multiple=True, help="QUESTION=LABEL comment field. Repeat for multiple questions.")
    @click.option("--select-exact-answer", "exact_answer_specs", multiple=True, help="QUESTION=ANSWER multiple-choice attention check.")
    @click.option("--interview-mode", "interview_mode_specs", multiple=True, help="QUESTION=text|voice|both.")
    @click.option("--interview-role", "interview_role_specs", multiple=True, help="QUESTION=interviewer|interviewee. The AI asks or answers questions.")
    @click.option("--text-language", "text_language_specs", multiple=True, help="QUESTION=LANGUAGE for typed interviews. Use with --voice-language for both modes.")
    @click.option("--voice-language", "voice_language_specs", multiple=True, help="QUESTION=LANGUAGE for voice interviews.")
    @click.option("--interviewer-name", "interviewer_name_specs", multiple=True, help="QUESTION=NAME for text interviews.")
    @click.option("--end-interview-message", "end_message_specs", multiple=True, help="QUESTION=MESSAGE shown when a text interview ends.")
    @click.option("--end-policy", "end_policy_specs", multiple=True, help="QUESTION=respondent|interviewer_gated.")
    @click.option("--interview-complete-message", "complete_message_specs", multiple=True, help="QUESTION=MESSAGE for interviewer-gated completion.")
    @click.option("--checklist-item", "checklist_item_specs", multiple=True, help="QUESTION:ID:LABEL:INSTRUCTIONS checklist item.")
    @click.option("--checklist-hidden", "hidden_checklist_questions", multiple=True, help="Question whose checklist is hidden from participants.")
    @click.option("--checklist-visible", "visible_checklist_questions", multiple=True, help="Question whose checklist is visible to participants.")
    @click.option("--custom-css", "custom_css_path", type=click.Path(exists=True, dir_okay=False), help="Replace the survey stylesheet. Target .edsl-question-text for prompt wording or .edsl-option-label for choice labels. See ep skills show edsl-human-survey-css.")
    @click.option("--inline-options", "inline_questions", multiple=True, metavar="QUESTION", help="Arrange the radio options of a linear scale or multiple-choice question in a horizontal row that wraps on smaller screens. Repeat for additional questions.")
    @click.option("--append-css", "append_css_paths", multiple=True, type=click.Path(exists=True, dir_okay=False), help="Embed additional CSS after the existing styles. Repeat in cascade order.")
    @click.option("--javascript", "javascript_specs", multiple=True, help="QUESTION:HOOK=FILE, e.g. rating:question.ready=rating.js. Use this.getQuestionContainer() for the question and ep.log(eventName, payload) to record an event. Repeat for multiple questions.")
    @click.option("--clear-javascript", "clear_javascript_questions", multiple=True, metavar="QUESTION", help="Remove this question's JavaScript from the local settings. Repeat for additional questions.")
    @click.option("--logo-asset", "logo_asset", default=None, help="Asset UUID to show as the survey's logo. Upload one with 'ep humanize assets upload'.")
    @click.option("--logo-file", "logo_file", default=None, type=click.Path(exists=True), help="Not available here: upload with 'ep humanize assets upload', then pass --logo-asset.")
    @click.option("--logo-alt", "logo_alt", default=None, help="Alt text naming the organization the logo identifies, e.g. \"Acme Research logo\".")
    @click.option("--logo-decorative", "logo_decorative", is_flag=True, default=False, help="Mark the logo decorative, rendering it with an empty alt.")
    @click.option("--logo-position", "logo_position", default=None, type=click.Choice(["left", "center", "right"]), help="Where the logo sits in the banner. Omit to use the default.")
    @click.option("--back-button", is_flag=True, default=False, help="Enable Back navigation for respondents.")
    @click.option("--no-back-past", "no_back_past_questions", multiple=True, help="Question name where Back to earlier questions becomes unavailable. Later questions can still return here.")
    @click.option("--show-response-summary/--no-response-summary", default=None,
                  help="Show a printable copy of supported answers after a browser submission.")
    @click.option("--budget-sliders", "budget_slider_specs", multiple=True,
                  help="QUESTION=JSON map of whole starting amounts by budget option. Repeat per question.")
    @collection_options
    @click.option("--transcribe-handwriting/--no-transcribe-handwriting", default=None, help="Allow owner-requested AI handwriting drafts and print a disclosure.")
    @click.option("--page-size", type=PAGE_SIZE, help="Printed sheet or card size.")
    @click.option("--card-logo-asset", "card_logo_asset", default=None, help="Asset UUID to print in the card header. Upload one with 'ep humanize assets upload'.")
    @click.option("--card-accent", help="Card accent color, e.g. '#005E64'.")
    @click.option("--card-font", type=click.Choice(["serif", "sans"]), help="Card heading and prompt typeface.")
    @click.option("--card-label", help="Small heading above the card title.")
    @click.option("--card-note", help="Short note under the card instructions.")
    @click.option("--packets", type=click.IntRange(0, 500), help="Default number of numbered packets, one per person.")
    @click.option("--paper-mode", multiple=True, metavar="QUESTION=MODE", help="Choose auto, paper or online for a question. Repeatable.")
    @click.option("--allow-online-first/--wait-for-paper", default=None, help="Allow independent online answers before a staff scan.")
    @click.option("--paper-layout", multiple=True, metavar="QUESTION=LAYOUT", help="Choose x (mark a point), bracket (mark a range), bubbles, lines, grid, boxes, phone or histogram where supported. Repeatable.")
    @click.option("--writing-lines", multiple=True, metavar="QUESTION=N", help="Set 1 to 20 lines for a free-text question. Repeatable.")
    def humanize_schema_create(
        show_response_summary,
        budget_slider_specs,
        collection_mode,
        collection_instructions,
        transcribe_handwriting,
        page_size,
        card_accent,
        card_logo_asset,
        card_font,
        card_label,
        card_note,
        packets,
        writing_lines,
        paper_layout,
        paper_mode,
        allow_online_first,
        survey_path,
        base_path,
        output_path,
        presentation,
        optional_questions,
        required_questions,
        format_specs,
        slider_specs,
        comment_specs,
        exact_answer_specs,
        interview_mode_specs,
        interview_role_specs,
        voice_language_specs,
        text_language_specs,
        interviewer_name_specs,
        end_message_specs,
        end_policy_specs,
        complete_message_specs,
        checklist_item_specs,
        hidden_checklist_questions,
        visible_checklist_questions,
        custom_css_path,
        append_css_paths,
        inline_questions,
        javascript_specs,
        clear_javascript_questions,
        logo_asset,
        logo_file,
        logo_alt,
        logo_decorative,
        logo_position,
        back_button,
        no_back_past_questions,
    ):
        """Create or revise a local Humanize schema and validate it against the survey.

        \b
        Examples:
          ep humanize schema create --survey survey.ep --output humanize.json
          ep humanize schema create --survey survey.ep --base-schema current.json --back-button --no-back-past reveal --output revised.json
          ep humanize schema create --survey survey.ep --optional feedback --format rating=dropdown --comment rating="Why?"
          ep humanize schema create --survey survey.ep --slider age:18:99:1 --output humanize.json
          ep humanize schema create --survey survey.ep --interview-mode interview=both --text-language interview=spanish --voice-language interview=spanish
          ep humanize schema create --survey survey.ep --logo-asset <asset-uuid> --logo-alt "Acme Research logo"
          ep humanize schema create --survey survey.ep --javascript rating:question.ready=rating.js --output humanize.json
          ep humanize schema create --survey survey.ep --base-schema pilot.json.gz --clear-javascript rating --output public.json
        """
        _validate_logo_flags(
            allow_logo_file=False,
            logo_asset=logo_asset,
            logo_file=logo_file,
            logo_alt=logo_alt,
            logo_decorative=logo_decorative,
            logo_position=logo_position,
            clear_logo=False,
        )
        try:
            survey = _load_survey_object(survey_path, local=True)
            base_schema = _read_json_or_gzip(base_path) if base_path else None
            if base_path and not isinstance(base_schema, dict):
                raise ValueError("--base-schema must contain a JSON object.")
            schema = _build_humanize_schema_from_controls(
                survey=survey,
                base_schema=base_schema,
                optional_questions=optional_questions,
                required_questions=required_questions,
                format_specs=format_specs,
                slider_specs=slider_specs,
                comment_specs=comment_specs,
                exact_answer_specs=exact_answer_specs,
                interview_mode_specs=interview_mode_specs,
                interview_role_specs=interview_role_specs,
                voice_language_specs=voice_language_specs,
                text_language_specs=text_language_specs,
                interviewer_name_specs=interviewer_name_specs,
                end_message_specs=end_message_specs,
                end_policy_specs=end_policy_specs,
                complete_message_specs=complete_message_specs,
                checklist_item_specs=checklist_item_specs,
                hidden_checklist_questions=hidden_checklist_questions,
                visible_checklist_questions=visible_checklist_questions,
                custom_css_path=custom_css_path,
                append_css_paths=append_css_paths,
                inline_questions=inline_questions,
                javascript_specs=javascript_specs,
                clear_javascript_questions=clear_javascript_questions,
                logo_asset=logo_asset,
                logo_alt=logo_alt,
                logo_decorative=logo_decorative,
                logo_position=logo_position,
                clear_logo=False,
                back_button=back_button,
                no_back_past_questions=no_back_past_questions,
            )
            if show_response_summary is not None:
                _schema_section(schema, "survey")["show_response_summary"] = show_response_summary
            for name, text in _parse_key_value_specs(budget_slider_specs, "--budget-sliders"):
                starts = json.loads(text)
                if not isinstance(starts, dict):
                    raise ValueError("--budget-sliders needs a JSON object keyed by budget option.")
                _schema_section(schema, "questions", name)["budget_slider_positions"] = starts
            if presentation is not None:
                _schema_section(schema, "survey")["presentation"] = presentation
            set_print_defaults(
                schema,
                packets=packets,
                page_size=page_size,
                collection_mode=collection_mode,
                collection_instructions=collection_instructions,
                transcribe_handwriting=transcribe_handwriting,
            )
            card = dict(
                accent=card_accent,
                font=card_font,
                label=card_label,
                note=card_note,
            )
            if card_logo_asset:
                card["logo"] = {"type": "asset", "asset_uuid": card_logo_asset}
            for key, value in card.items():
                if value is not None:
                    _schema_section(schema, "survey", "paper", "style", "card")[
                        key
                    ] = value
            if allow_online_first is not None:
                _schema_section(schema, "survey", "paper")[
                    "allow_online_first"
                ] = allow_online_first
            for spec in paper_mode:
                name, sep, mode = spec.partition("=")
                if not name or not sep or mode not in ("paper", "online", "auto"):
                    raise ValueError(
                        "--paper-mode expects QUESTION=paper, online or auto."
                    )
                _schema_section(schema, "survey", "paper", "modes")[name] = mode
            for spec in paper_layout:
                name, sep, layout = spec.partition("=")
                if not sep or not name or not layout:
                    raise ValueError("--paper-layout expects QUESTION=LAYOUT.")
                _schema_section(schema, "questions", name, "paper")["layout"] = layout
            for spec in writing_lines:
                name, sep, lines = spec.partition("=")
                if (
                    not sep
                    or not name
                    or not lines.isdecimal()
                    or not 1 <= int(lines) <= 20
                ):
                    raise ValueError(
                        "--writing-lines expects QUESTION=N with N between 1 and 20."
                    )
                _schema_section(schema, "questions", name, "paper")["writing_lines"] = (
                    int(lines)
                )
            warnings = []
            _validate_humanize_schema(survey, schema, survey_path, warnings=warnings)
            data = {"schema": schema, "valid": True}
            if output_path:
                data["saved"] = _write_json_schema(schema, output_path)
            output(data, warnings=warnings)
        except SystemExit:
            raise
        except Exception as e:
            error(
                "VALIDATION_ERROR",
                str(e),
                suggestion=f"Check the schema controls and use ep surveys questions {shlex.quote(survey_path)} to see question names and wording.",
                exit_code=EXIT_VALIDATION,
            )


    @humanize.command("responses")
    @click.argument("human_survey_uuid")
    @click.option("--output", "-o", "output_path", default=None, help="Save responses to .ep, .json, or .json.gz.")
    @click.option(
        "--include-partial",
        "include_partial",
        is_flag=True,
        default=False,
        help="Also fetch responses still in progress; agent.response_status tells them apart.",
    )
    def humanize_responses(human_survey_uuid, output_path, include_partial):
        """Fetch human survey responses (completed only, unless --include-partial)."""
        try:
            from edsl.coop import Coop

            response_obj = Coop().get_human_survey_responses(
                human_survey_uuid, include_partial=include_partial
            )
            data = {
                "human_survey_uuid": human_survey_uuid,
                "include_partial": include_partial,
                "object_type": type(response_obj).__name__,
                "result_count": len(response_obj) if hasattr(response_obj, "__len__") else None,
            }
            if output_path:
                data["saved"] = _save_edsl_object(response_obj, output_path)
            else:
                # Repeat the flag, so the save gets the same responses just listed.
                partial_flag = " --include-partial" if include_partial else ""
                data["next_step"] = (
                    f"Use 'ep humanize responses {human_survey_uuid}{partial_flag} "
                    "--output responses.ep' to save the response data."
                )
            output(data)
        except SystemExit:
            raise
        except Exception as e:
            error(
                "HUMANIZE_ERROR",
                str(e),
                suggestion="Check the human survey UUID, output path, and Expected Parrot API key.",
                exit_code=EXIT_REMOTE,
            )


    @humanize.command("qr")
    @click.argument("human_survey_uuid")
    @click.option("--output", "-o", "output_path", required=True, help="PNG output path.")
    def humanize_qr(human_survey_uuid, output_path):
        """Generate a QR code for a human survey respondent URL."""
        try:
            from edsl.coop import Coop

            qr = Coop().get_human_survey_qr_code(human_survey_uuid)
            qr.save(output_path)
            output({"human_survey_uuid": human_survey_uuid, "saved_to": output_path})
        except ImportError as e:
            error(
                "DEPENDENCY_ERROR",
                str(e),
                exit_code=EXIT_ERROR,
            )
        except SystemExit:
            raise
        except Exception as e:
            error(
                "HUMANIZE_ERROR",
                str(e),
                suggestion="Check the human survey UUID, output path, and Expected Parrot API key.",
                exit_code=EXIT_REMOTE,
            )


    @humanize.command("respondents")
    @click.argument("human_survey_uuid")
    @click.option("--page", default=1, type=int, help="Page number.")
    @click.option("--page_size", default=50, type=int, help="Results per page.")
    @click.option("--all", "all_pages", is_flag=True, help="Fetch every page and return one list.")
    @click.option(
        "--status",
        default=None,
        help="Comma-separated response statuses to keep: not_started, in_progress, completed.",
    )
    @click.option(
        "--updated-since",
        default=None,
        help="Keep respondents with response activity at or after this ISO 8601 time (naive times are UTC).",
    )
    @click.option(
        "--link-expired/--link-active",
        "link_expired",
        default=None,
        help="Keep respondents whose personal link is expired, or isn't.",
    )
    def humanize_respondents(human_survey_uuid, page, page_size, all_pages, status, updated_since, link_expired):
        """List human survey respondents with their status and response timestamps.

        Each respondent has agent_index, respondent_uuid, url, response_status,
        started_at, completed_at, last_activity_at and link_expired_at. To poll for
        response activity, pass the time of your previous read as --updated-since.
        """
        try:
            from edsl.coop import Coop

            coop = Coop()
            if all_pages:
                respondents = coop._get_all_human_survey_respondents(
                    human_survey_uuid,
                    page_size=page_size,
                    status=status,
                    updated_since=updated_since,
                    link_expired=link_expired,
                )
                output(jsonable({"respondents": respondents, "total": len(respondents)}))
                return
            output(jsonable(coop.get_human_survey_respondents(
                human_survey_uuid,
                page=page,
                page_size=page_size,
                status=status,
                updated_since=updated_since,
                link_expired=link_expired,
            )))
        except SystemExit:
            raise
        except Exception as e:
            error("HUMANIZE_ERROR", str(e), exit_code=EXIT_REMOTE)


    def _respondent_link_change(action, human_survey_uuid, respondent_uuids, agent_indexes):
        if not respondent_uuids and not agent_indexes:
            _humanize_usage_error("Supply --respondent or --agent-index at least once.")
        try:
            from edsl.coop import Coop

            method = getattr(Coop(), f"{action}_human_survey_respondent_links")
            output(jsonable(method(
                human_survey_uuid,
                respondent_uuids=list(respondent_uuids),
                agent_indexes=list(agent_indexes),
            )))
        except SystemExit:
            raise
        except Exception as e:
            error("HUMANIZE_ERROR", str(e), exit_code=EXIT_REMOTE)


    @humanize.command("expire-links")
    @click.argument("human_survey_uuid")
    @click.option("--respondent", "respondent_uuids", multiple=True, help="Respondent uuid. Repeat for several.")
    @click.option("--agent-index", "agent_indexes", multiple=True, type=int, help="Agent-list index. Repeat for several.")
    def humanize_expire_links(human_survey_uuid, respondent_uuids, agent_indexes):
        """Expire respondents' personal links.

        A visit to an expired link shows the survey as closed; someone already
        partway through can still finish. Completed respondents are unchanged.
        Nothing changes unless every named respondent belongs to the survey. A
        respondent's response_status stays as it was; link_expired_at records the
        expiry.
        """
        _respondent_link_change("expire", human_survey_uuid, respondent_uuids, agent_indexes)


    @humanize.command("reopen-links")
    @click.argument("human_survey_uuid")
    @click.option("--respondent", "respondent_uuids", multiple=True, help="Respondent uuid. Repeat for several.")
    @click.option("--agent-index", "agent_indexes", multiple=True, type=int, help="Agent-list index. Repeat for several.")
    def humanize_reopen_links(human_survey_uuid, respondent_uuids, agent_indexes):
        """Reopen expired personal links.

        Respondents whose links aren't expired are left unchanged.
        """
        _respondent_link_change("reopen", human_survey_uuid, respondent_uuids, agent_indexes)


    @humanize.command("links")
    @click.argument("human_survey_uuid")
    @click.option("--output", "-o", "output_path", required=True, type=click.Path(dir_okay=False), help="CSV output path. Required because respondent links are sensitive.")
    @click.option("--qr-dir", default=None, type=click.Path(file_okay=False), help="Also write one personal QR-code PNG per respondent.")
    @click.option("--include-preview-urls", is_flag=True, help="Include non-saving preview URLs in the CSV.")
    @click.option("--no-strict", is_flag=True, help="Keep unmatched agent/respondent rows instead of failing.")
    def humanize_links(human_survey_uuid, output_path, qr_dir, include_preview_urls, no_strict):
        """Export roster traits and personal respondent links to CSV.

        Personal links and QR codes are bearer credentials. The command writes
        them to files and returns metadata only; it never prints the links.
        """
        try:
            from edsl.coop import Coop

            links = Coop().get_human_survey_respondent_links(
                human_survey_uuid,
                include_preview_urls=include_preview_urls,
                strict=not no_strict,
            )
            rows = links.to_dicts(remove_prefix=False)
            qr_paths = []

            if qr_dir is not None:
                from edsl.dataset import Dataset
                from edsl.scenarios.contrib.qr_code import QRCode

                qr_directory = Path(qr_dir)
                qr_directory.mkdir(parents=True, exist_ok=True)
                for row in rows:
                    url = row.get("url")
                    respondent_uuid = row.get("respondent_uuid")
                    if not url or not respondent_uuid:
                        row["qr_path"] = None
                        continue
                    qr_path = qr_directory / f"respondent-{respondent_uuid}.png"
                    # Private, and replaced only by a complete image: each code is a
                    # respondent's credential.
                    with private_output(qr_path) as temp:
                        QRCode(url).save(str(temp))
                    row["qr_path"] = str(qr_path)
                    qr_paths.append(str(qr_path))
                column_names = list(rows[0]) if rows else ["qr_path"]
                links = Dataset([
                    {column: [row.get(column) for row in rows]}
                    for column in column_names
                ])

            # Private, since the links are credentials, and swapped in only once
            # written in full, so a failure never erases the previous export.
            with private_output(output_path) as temp:
                links.to_csv(filename=str(temp))
            output({
                "human_survey_uuid": human_survey_uuid,
                "saved_to": output_path,
                "respondent_count": len(rows),
                "qr_directory": qr_dir,
                "qr_count": len(qr_paths),
                "sensitive": True,
                "warning": (
                    "Personal respondent links and QR codes are bearer credentials; "
                    "share each one only with its intended respondent."
                ),
            })
        except ImportError as e:
            error(
                "DEPENDENCY_ERROR",
                str(e),
                exit_code=EXIT_ERROR,
            )
        except SystemExit:
            raise
        except Exception as e:
            error(
                "HUMANIZE_ERROR",
                str(e),
                suggestion="Check that the survey has an attached agent list and that the output paths are writable.",
                exit_code=EXIT_REMOTE,
            )


    @humanize.command("events")
    @click.argument("human_survey_uuid")
    @click.option("--after", default=None, help="Only events after this event id, e.g. the next_cursor from an earlier run.")
    @click.option("--limit", default=200, type=int, help="Events per request, at most 200.")
    @click.option("--all", "fetch_all", is_flag=True, default=False, help="Fetch every event, not one batch. Requires --output.")
    @click.option("--output", "-o", "output_path", default=None, type=click.Path(dir_okay=False), help="Save events to a .json or .jsonl file.")
    @click.option("--count", "count_only", is_flag=True, default=False, help="Print how many events the survey has, and fetch none.")
    @click.option("--include-previews", is_flag=True, default=False, help="Also include events from preview links, each marked is_preview.")
    def humanize_events(human_survey_uuid, after, limit, fetch_all, output_path, count_only, include_previews):
        """Get the events a human survey's custom JavaScript logged, oldest first.

        A question hook records an event with ep.log(eventName, payload). Each
        downloaded event includes its question_name and response_uuid so you can
        associate it with the respondent's answers. For a hook example, run
        ep skills show edsl-human-survey-javascript --reference references/detailed-guide.md.

        Events from preview links are left out unless --include-previews. Each result
        carries next_cursor: pass it back as --after, with the same --include-previews,
        to get only newer events. Use ep results event-summary to count respondents
        who logged an event in full downloads. For custom joins, see ep results sql --help.

        \b
        Examples:
          ep humanize events <uuid>
          ep humanize events <uuid> --all --output events.jsonl
          ep humanize events <uuid> --all --after <next_cursor> --output new.jsonl
          ep humanize events <uuid> --count
        """
        if count_only and (fetch_all or output_path or after):
            _humanize_usage_error("--count cannot be combined with --all, --after or --output.")
        # Payloads hold whatever an author's script chose to log, which can be
        # sensitive, so a whole log goes to a file rather than the terminal.
        if fetch_all and not output_path:
            _humanize_usage_error("--all requires --output.")
        file_format = _events_file_format(output_path) if output_path else None
        try:
            from edsl.coop import Coop

            coop = Coop()
            if count_only:
                output({
                    "human_survey_uuid": human_survey_uuid,
                    "total": coop.count_human_survey_events(
                        human_survey_uuid, include_previews=include_previews
                    ),
                })
                return
            if fetch_all:
                batches = coop._iter_human_survey_event_batches(
                    human_survey_uuid,
                    after=after,
                    limit=limit,
                    include_previews=include_previews,
                )
            else:
                batch = coop.get_human_survey_events(
                    human_survey_uuid,
                    after=after,
                    limit=limit,
                    include_previews=include_previews,
                )
                if not output_path:
                    output(jsonable(batch))
                    return
                batches = [batch]
            event_count, last_batch = _stream_events_to_file(
                batches, output_path, file_format
            )
            output({
                "human_survey_uuid": human_survey_uuid,
                "saved_to": output_path,
                "format": file_format,
                "event_count": event_count,
                "next_cursor": last_batch["next_cursor"] if last_batch else after,
                "has_more": bool(last_batch and last_batch["has_more"]),
            })
        except SystemExit:
            raise
        except Exception as e:
            error(
                "HUMANIZE_ERROR",
                str(e),
                suggestion="Check the human survey UUID, output path, and Expected Parrot API key.",
                exit_code=EXIT_REMOTE,
            )


    @humanize.command("interactions")
    @click.argument("human_survey_uuid")
    @click.option("--after", default=None, help="Only rows after this one's id, e.g. the next_cursor from an earlier run.")
    @click.option("--limit", default=100, type=int, help="Rows per request, at most 100.")
    @click.option("--response", "response_uuid", default=None, help="Only this response's rows.")
    @click.option("--all", "fetch_all", is_flag=True, default=False, help="Fetch every row, not one batch. Requires --output.")
    @click.option("--output", "-o", "output_path", default=None, type=click.Path(dir_okay=False), help="Save rows to a .json or .jsonl file.")
    @click.option("--count", "count_only", is_flag=True, default=False, help="Print how many rows there are, and fetch none.")
    @click.option("--include-previews", is_flag=True, default=False, help="Also include rows from preview links, each marked is_preview.")
    def humanize_interactions(human_survey_uuid, after, limit, response_uuid, fetch_all, output_path, count_only, include_previews):
        """Get a survey's interaction trace, in the order rows were received: what
        respondents did on a survey with the AI assistant on. Sort a response's rows
        by session_started_at, then seq, for the order they happened.

        Rows from preview links are left out unless --include-previews. Each result
        carries next_cursor: pass it back as --after, with the same filters, to get
        only newer rows.

        \b
        Examples:
          ep humanize interactions <uuid>
          ep humanize interactions <uuid> --all --output interactions.jsonl
          ep humanize interactions <uuid> --response <response-uuid> --all -o one.json
          ep humanize interactions <uuid> --count
        """
        if count_only and (fetch_all or output_path or after):
            _humanize_usage_error("--count cannot be combined with --all, --after or --output.")
        # Rows hold respondents' answers as they typed them, so a whole trace goes to
        # a file rather than the terminal.
        if fetch_all and not output_path:
            _humanize_usage_error("--all requires --output.")
        file_format = _events_file_format(output_path) if output_path else None
        filters = {"response_uuid": response_uuid, "include_previews": include_previews}
        try:
            from edsl.coop import Coop

            coop = Coop()
            if count_only:
                output({
                    "human_survey_uuid": human_survey_uuid,
                    "total": coop.count_human_survey_interactions(human_survey_uuid, **filters),
                })
                return
            if fetch_all:
                batches = coop._iter_human_survey_interaction_batches(
                    human_survey_uuid, after=after, limit=limit, **filters
                )
            else:
                batch = coop.get_human_survey_interactions(
                    human_survey_uuid, after=after, limit=limit, **filters
                )
                if not output_path:
                    output(jsonable(batch))
                    return
                batches = [batch]
            row_count, last_batch = _stream_events_to_file(
                batches, output_path, file_format, key="interactions"
            )
            output({
                "human_survey_uuid": human_survey_uuid,
                "saved_to": output_path,
                "format": file_format,
                "interaction_count": row_count,
                "next_cursor": last_batch["next_cursor"] if last_batch else after,
                "has_more": bool(last_batch and last_batch["has_more"]),
            })
        except SystemExit:
            raise
        except Exception as e:
            error(
                "HUMANIZE_ERROR",
                str(e),
                suggestion="Check the human survey UUID, output path, and Expected Parrot API key.",
                exit_code=EXIT_REMOTE,
            )


    @humanize.group("assistant", invoke_without_command=True)
    @click.pass_context
    def humanize_assistant(ctx):
        """Get what a survey's AI assistant did: its conversations, turns and the
        answers it filled.

        \b
        Examples:
          ep humanize assistant conversations <uuid> --output conversations.jsonl
          ep humanize assistant messages <uuid> --all --output messages.jsonl
          ep humanize assistant turns <uuid> --all --output turns.jsonl
          ep humanize assistant edits <uuid> --turn <turn-uuid>
        """
        if ctx.invoked_subcommand is None:
            output({
                "commands": ["summary", "conversations", "threads", "messages", "turns", "edits", "pages", "configs"],
                "help": "Use 'ep humanize assistant <command> --help' for details.",
            })

    @humanize_assistant.command("threads")
    @click.argument("human_survey_uuid")
    @click.option("--after", default=None, help="Only threads after this one, e.g. the next_cursor from an earlier run.")
    @click.option("--limit", default=100, type=int, help="Rows per request, at most 100.")
    @click.option("--response", "response_uuid", default=None, help="Only this response's thread.")
    @click.option("--all", "fetch_all", is_flag=True, default=False, help="Fetch every row, not one batch. Requires --output.")
    @click.option("--output", "-o", "output_path", default=None, type=click.Path(dir_okay=False), help="Save rows to a .json or .jsonl file.")
    @click.option("--include-previews", is_flag=True, default=False, help="Also include threads from preview links, each marked is_preview.")
    def humanize_assistant_threads(human_survey_uuid, after, limit, response_uuid, fetch_all, output_path, include_previews):
        """Get a survey's AI assistant threads, in the order they began: one per
        response the assistant was offered to, whether or not the respondent
        chatted, with its status, turn count, trace state and, for the survey's
        owner, credits.

        Rows from preview links are left out unless --include-previews. Each result
        carries next_cursor: pass it back as --after, with the same filters, to get
        only newer threads.

        \b
        Examples:
          ep humanize assistant threads <uuid>
          ep humanize assistant threads <uuid> --all --output threads.jsonl
        """
        _humanize_rows(
            human_survey_uuid,
            key="threads",
            fetch_name="get_human_survey_assistant_threads",
            iterate_name="_iter_human_survey_assistant_thread_batches",
            after=after,
            limit=limit,
            fetch_all=fetch_all,
            output_path=output_path,
            filters={"response_uuid": response_uuid, "include_previews": include_previews},
        )

    @humanize_assistant.command("pages")
    @click.argument("human_survey_uuid")
    @click.option("--after", default=None, help="Only pages after this one, e.g. the next_cursor from an earlier run.")
    @click.option("--limit", default=100, type=int, help="Rows per request, at most 100.")
    @click.option("--response", "response_uuid", default=None, help="Only this response's pages.")
    @click.option("--all", "fetch_all", is_flag=True, default=False, help="Fetch every row, not one batch. Requires --output.")
    @click.option("--output", "-o", "output_path", default=None, type=click.Path(dir_okay=False), help="Save rows to a .json or .jsonl file.")
    @click.option("--include-previews", is_flag=True, default=False, help="Also include preview links.")
    def humanize_assistant_pages(human_survey_uuid, after, limit, response_uuid, fetch_all, output_path, include_previews):
        """Get the pages a survey served with the AI assistant on, in the order
        they were served: what each offered (whether the chat was shown, which
        questions it could fill) and the config its turns ran on.

        Rows from preview links are left out unless --include-previews. Each result
        carries next_cursor: pass it back as --after, with the same filters, to get
        only newer rows.

        \b
        Examples:
          ep humanize assistant pages <uuid>
          ep humanize assistant pages <uuid> --all --output pages.jsonl
        """
        _humanize_rows(
            human_survey_uuid,
            key="pages",
            fetch_name="get_human_survey_assistant_pages",
            iterate_name="_iter_human_survey_assistant_page_batches",
            after=after,
            limit=limit,
            fetch_all=fetch_all,
            output_path=output_path,
            filters={"response_uuid": response_uuid, "include_previews": include_previews},
        )

    @humanize_assistant.command("configs")
    @click.argument("human_survey_uuid")
    @click.option("--after", default=None, help="Only configs after this one, e.g. the next_cursor from an earlier run.")
    @click.option("--limit", default=20, type=int, help="Rows per request, at most 20.")
    @click.option("--response", "response_uuid", default=None, help="Only the configs this response's pages ran on.")
    @click.option("--all", "fetch_all", is_flag=True, default=False, help="Fetch every row, not one batch. Requires --output.")
    @click.option("--output", "-o", "output_path", default=None, type=click.Path(dir_okay=False), help="Save rows to a .json or .jsonl file.")
    @click.option("--include-previews", is_flag=True, default=False, help="Also include preview links.")
    def humanize_assistant_configs(human_survey_uuid, after, limit, response_uuid, fetch_all, output_path, include_previews):
        """Get the AI assistant configs a survey's pages were served with: the
        settings with one page's question overrides, as served, and how many
        pages ran on each. Question overrides make several configs even when
        nothing changed during fielding.

        Rows from preview links are left out unless --include-previews. Each result
        carries next_cursor: pass it back as --after, with the same filters, to get
        only newer rows.

        \b
        Examples:
          ep humanize assistant configs <uuid>
          ep humanize assistant configs <uuid> --all --output configs.jsonl
        """
        _humanize_rows(
            human_survey_uuid,
            key="configs",
            fetch_name="get_human_survey_assistant_configs",
            iterate_name="_iter_human_survey_assistant_config_batches",
            after=after,
            limit=limit,
            fetch_all=fetch_all,
            output_path=output_path,
            filters={"response_uuid": response_uuid, "include_previews": include_previews},
        )

    @humanize_assistant.command("turns")
    @click.argument("human_survey_uuid")
    @click.option("--after", default=None, help="Only turns after this one, e.g. the next_cursor from an earlier run.")
    @click.option("--limit", default=100, type=int, help="Rows per request, at most 100.")
    @click.option("--response", "response_uuid", default=None, help="Only this response's turns.")
    @click.option("--all", "fetch_all", is_flag=True, default=False, help="Fetch every row, not one batch. Requires --output.")
    @click.option("--output", "-o", "output_path", default=None, type=click.Path(dir_okay=False), help="Save rows to a .json or .jsonl file.")
    @click.option("--include-previews", is_flag=True, default=False, help="Also include turns from preview links, each marked is_preview.")
    def humanize_assistant_turns(human_survey_uuid, after, limit, response_uuid, fetch_all, output_path, include_previews):
        """Get a survey's AI assistant turns, in the order they ended: one per
        respondent message it answered, with how it ended, timing, tokens, edit
        counts, errors and, for the survey's owner, credits. No message text.

        Rows from preview links are left out unless --include-previews. Each result
        carries next_cursor: pass it back as --after, with the same filters, to get
        only newer turns.

        \b
        Examples:
          ep humanize assistant turns <uuid>
          ep humanize assistant turns <uuid> --all --output turns.jsonl
          ep humanize assistant turns <uuid> --response <response-uuid>
        """
        _humanize_rows(
            human_survey_uuid,
            key="turns",
            fetch_name="get_human_survey_assistant_turns",
            iterate_name="_iter_human_survey_assistant_turn_batches",
            after=after,
            limit=limit,
            fetch_all=fetch_all,
            output_path=output_path,
            filters={"response_uuid": response_uuid, "include_previews": include_previews},
        )

    @humanize_assistant.command("edits")
    @click.argument("human_survey_uuid")
    @click.option("--after", default=None, help="Only edits after this one, e.g. the next_cursor from an earlier run.")
    @click.option("--limit", default=100, type=int, help="Rows per request, at most 100.")
    @click.option("--response", "response_uuid", default=None, help="Only this response's edits.")
    @click.option("--turn", "turn", default=None, help="Only this turn's edits.")
    @click.option("--all", "fetch_all", is_flag=True, default=False, help="Fetch every row, not one batch. Requires --output.")
    @click.option("--output", "-o", "output_path", default=None, type=click.Path(dir_okay=False), help="Save rows to a .json or .jsonl file.")
    @click.option("--include-previews", is_flag=True, default=False, help="Also include edits from preview links, each marked is_preview.")
    def humanize_assistant_edits(human_survey_uuid, after, limit, response_uuid, turn, fetch_all, output_path, include_previews):
        """Get the answers a survey's AI assistant asked to fill in, rejected ones
        included, in the order their turns ended, with each one's latest outcome in
        the form.

        Rows from preview links are left out unless --include-previews. Each result
        carries next_cursor: pass it back as --after, with the same filters, to get
        only newer edits.

        \b
        Examples:
          ep humanize assistant edits <uuid>
          ep humanize assistant edits <uuid> --turn <turn-uuid>
          ep humanize assistant edits <uuid> --all --output edits.jsonl
        """
        _humanize_rows(
            human_survey_uuid,
            key="edits",
            fetch_name="get_human_survey_assistant_edits",
            iterate_name="_iter_human_survey_assistant_edit_batches",
            after=after,
            limit=limit,
            fetch_all=fetch_all,
            output_path=output_path,
            filters={
                "response_uuid": response_uuid,
                "turn": turn,
                "include_previews": include_previews,
            },
        )

    @humanize_assistant.command("messages")
    @click.argument("human_survey_uuid")
    @click.option("--after", default=None, help="Only turns after this one, e.g. the next_cursor from an earlier run.")
    @click.option("--limit", default=100, type=int, help="Turns per request, at most 100.")
    @click.option("--response", "response_uuid", default=None, help="Only this response's conversation.")
    @click.option("--turn", "turn", default=None, help="Only this turn's rows.")
    @click.option("--all", "fetch_all", is_flag=True, default=False, help="Fetch every row, not one batch. Requires --output.")
    @click.option("--output", "-o", "output_path", default=None, type=click.Path(dir_okay=False), help="Save rows to a .json or .jsonl file.")
    @click.option("--include-previews", is_flag=True, default=False, help="Also include rows from preview links, each marked is_preview.")
    def humanize_assistant_messages(human_survey_uuid, after, limit, response_uuid, turn, fetch_all, output_path, include_previews):
        """Get a survey's AI assistant conversations: one row per thing the chat
        showed, each turn's rows together and in order.

        Rows from preview links are left out unless --include-previews. Each result
        carries next_cursor: pass it back as --after, with the same filters, to get
        only newer turns.

        \b
        Examples:
          ep humanize assistant messages <uuid> --all --output messages.jsonl
          ep humanize assistant messages <uuid> --response <response-uuid>
          ep humanize assistant messages <uuid> --turn <turn-uuid>
        """
        _humanize_rows(
            human_survey_uuid,
            key="messages",
            fetch_name="get_human_survey_assistant_messages",
            iterate_name="_iter_human_survey_assistant_message_batches",
            after=after,
            limit=limit,
            fetch_all=fetch_all,
            output_path=output_path,
            filters={
                "response_uuid": response_uuid,
                "turn": turn,
                "include_previews": include_previews,
            },
        )

    @humanize_assistant.command("summary")
    @click.argument("human_survey_uuid")
    @click.option("--include-previews", is_flag=True, default=False, help="Also count preview links.")
    def humanize_assistant_summary(human_survey_uuid, include_previews):
        """Get a survey's AI assistant data in numbers: respondents offered and who
        chatted, turns by status, the assistant's edits by outcome, the interaction
        trace's size, settings versions and, for the survey's owner, credits.

        Start here to decide what else to fetch.
        """
        try:
            from edsl.coop import Coop

            output(
                Coop().get_human_survey_assistant_summary(
                    human_survey_uuid, include_previews=include_previews
                )
            )
        except SystemExit:
            raise
        except Exception as e:
            error(
                "HUMANIZE_ERROR",
                str(e),
                suggestion="Check the human survey UUID and Expected Parrot API key.",
                exit_code=EXIT_REMOTE,
            )

    @humanize_assistant.command("conversations")
    @click.argument("human_survey_uuid")
    @click.option("--response", "response_uuid", default=None, help="Only this response's rows.")
    @click.option("--output", "-o", "output_path", default=None, type=click.Path(dir_okay=False), help="Save rows to a .json or .jsonl file. Required unless --response.")
    @click.option("--include-previews", is_flag=True, default=False, help="Also include rows from preview links, each marked is_preview.")
    def humanize_assistant_conversations(human_survey_uuid, response_uuid, output_path, include_previews):
        """Get each respondent's survey with the AI assistant as the owner's page
        shows it: the chat, the assistant's edits and everything the respondent
        did, in one order, one row per thing that happened.

        Rows are grouped by response, in position order; each row's kind decides
        its fields. Rows from preview links are left out unless
        --include-previews.

        \b
        Examples:
          ep humanize assistant conversations <uuid> --output conversations.jsonl
          ep humanize assistant conversations <uuid> --response <response-uuid>
        """
        # Rows hold what respondents wrote, so a whole survey goes to a file rather
        # than the terminal.
        if not response_uuid and not output_path:
            _humanize_usage_error("--output is required unless --response is given.")
        file_format = _events_file_format(output_path) if output_path else None
        try:
            from edsl.coop import Coop

            rows = Coop().get_all_human_survey_assistant_conversations(
                human_survey_uuid,
                response_uuid=response_uuid,
                include_previews=include_previews,
            )
            if not output_path:
                output(jsonable({"conversations": rows}))
                return
            row_count, _ = _stream_events_to_file(
                [{"conversations": rows}], output_path, file_format, key="conversations"
            )
            output({
                "human_survey_uuid": human_survey_uuid,
                "saved_to": output_path,
                "format": file_format,
                "row_count": row_count,
            })
        except SystemExit:
            raise
        except Exception as e:
            error(
                "HUMANIZE_ERROR",
                str(e),
                suggestion="Check the human survey UUID, output path, and Expected Parrot API key.",
                exit_code=EXIT_REMOTE,
            )

    def _humanize_rows(
        human_survey_uuid, *, key, fetch_name, iterate_name, after, limit,
        fetch_all, output_path, filters,
    ):
        """Print one batch of a collection, or save one batch or every batch to a
        file: what each assistant data command does with its own Coop methods."""
        # Rows can hold respondents' answers, so a whole collection goes to a file
        # rather than the terminal.
        if fetch_all and not output_path:
            _humanize_usage_error("--all requires --output.")
        file_format = _events_file_format(output_path) if output_path else None
        try:
            from edsl.coop import Coop

            coop = Coop()
            if fetch_all:
                batches = getattr(coop, iterate_name)(
                    human_survey_uuid, after=after, limit=limit, **filters
                )
            else:
                batch = getattr(coop, fetch_name)(
                    human_survey_uuid, after=after, limit=limit, **filters
                )
                if not output_path:
                    output(jsonable(batch))
                    return
                batches = [batch]
            row_count, last_batch = _stream_events_to_file(
                batches, output_path, file_format, key=key
            )
            output({
                "human_survey_uuid": human_survey_uuid,
                "saved_to": output_path,
                "format": file_format,
                f"{key[:-1]}_count": row_count,
                "next_cursor": last_batch["next_cursor"] if last_batch else after,
                "has_more": bool(last_batch and last_batch["has_more"]),
            })
        except SystemExit:
            raise
        except Exception as e:
            error(
                "HUMANIZE_ERROR",
                str(e),
                suggestion="Check the human survey UUID, output path, and Expected Parrot API key.",
                exit_code=EXIT_REMOTE,
            )

    @humanize.group("state", invoke_without_command=True)
    @click.pass_context
    def humanize_state(ctx):
        """Get the data of a survey's shared state: its values now, and every read and
        write that led to them.

        \b
        Examples:
          ep humanize state current <uuid>
          ep humanize state scopes <uuid>
          ep humanize state events <uuid> --all --output state-events.jsonl
        """
        if ctx.invoked_subcommand is None:
            output({
                "commands": ["current", "scopes", "events"],
                "help": "Use 'ep humanize state <command> --help' for details.",
            })

    @humanize_state.command("current")
    @click.argument("human_survey_uuid")
    @click.option("--scope", default=None, help="The key of the scope to show, from 'ep humanize state scopes'. Default: the one used last.")
    @click.option("--preview", is_flag=True, default=False, help="Show the state that previews share, instead of respondents'.")
    def humanize_state_current(human_survey_uuid, scope, preview):
        """Get each machine's values now and whether it's complete, in one scope:
        a group of respondents who share a copy of the state.

        summary counts the writes that were applied, changed nothing (noop) or were
        rejected. Before the first response, scope is null and the values are the
        starting ones.
        """
        try:
            from edsl.coop import Coop

            output(
                jsonable(
                    Coop().get_human_survey_state(
                        human_survey_uuid, scope=scope, preview=preview
                    )
                )
            )
        except SystemExit:
            raise
        except Exception as e:
            error(
                "HUMANIZE_ERROR",
                str(e),
                suggestion="Check the human survey UUID, scope key, and Expected Parrot API key.",
                exit_code=EXIT_REMOTE,
            )

    @humanize_state.command("scopes")
    @click.argument("human_survey_uuid")
    @click.option("--after", default=None, help="Only scopes after this one's key, e.g. the next_cursor from an earlier run.")
    @click.option("--limit", default=200, type=int, help="Scopes per request, at most 200.")
    @click.option("--all", "fetch_all", is_flag=True, default=False, help="Fetch every scope, not one batch. Requires --output.")
    @click.option("--output", "-o", "output_path", default=None, type=click.Path(dir_okay=False), help="Save scopes to a .json or .jsonl file.")
    @click.option("--preview", is_flag=True, default=False, help="Get the scopes previews have used, instead of respondents'.")
    def humanize_state_scopes(human_survey_uuid, after, limit, fetch_all, output_path, preview):
        """Get the scopes respondents have used, in the order each was first used.

        A scope's value is what its respondents have in common, such as a country.
        Pass its key as --scope to 'current' or 'events'. A text key includes its
        double quotes, so wrap it in single quotes: --scope '"US"'.
        """
        _humanize_rows(
            human_survey_uuid,
            key="scopes",
            fetch_name="get_human_survey_state_scopes",
            iterate_name="_iter_human_survey_state_scope_batches",
            after=after,
            limit=limit,
            fetch_all=fetch_all,
            output_path=output_path,
            filters={"preview": preview},
        )

    @humanize_state.command("events")
    @click.argument("human_survey_uuid")
    @click.option("--after", default=None, help="Only events after this one's id, e.g. the next_cursor from an earlier run.")
    @click.option("--limit", default=200, type=int, help="Events per request, at most 200.")
    @click.option("--response", "response_uuid", default=None, help="Only this response's events.")
    @click.option("--machine", default=None, help="Only this machine's events.")
    @click.option("--scope", default=None, help="Only events in the scope with this key, from 'ep humanize state scopes'.")
    @click.option("--result", default=None, type=click.Choice(["applied", "noop", "rejected", "read"]), help="Only reads, or only writes that changed something, changed nothing or were rejected.")
    @click.option("--all", "fetch_all", is_flag=True, default=False, help="Fetch every event, not one batch. Requires --output.")
    @click.option("--output", "-o", "output_path", default=None, type=click.Path(dir_okay=False), help="Save events to a .json or .jsonl file.")
    @click.option("--preview", is_flag=True, default=False, help="Get the previews' events, instead of respondents'.")
    def humanize_state_events(human_survey_uuid, after, limit, response_uuid, machine, scope, result, fetch_all, output_path, preview):
        """Get every read and write of a survey's shared state, oldest first: the
        response and question, the machine, and what a write changed or a read gave
        the survey page.

        response_uuid matches agent.response_uuid in the survey's results. Each
        result carries next_cursor: pass it back as --after, with the same filters,
        to get only newer events.

        \b
        Examples:
          ep humanize state events <uuid> --result rejected
          ep humanize state events <uuid> --machine balance --result read
          ep humanize state events <uuid> --all --output state-events.jsonl
        """
        _humanize_rows(
            human_survey_uuid,
            key="events",
            fetch_name="get_human_survey_state_events",
            iterate_name="_iter_human_survey_state_event_batches",
            after=after,
            limit=limit,
            fetch_all=fetch_all,
            output_path=output_path,
            filters={
                "response_uuid": response_uuid,
                "machine": machine,
                "scope": scope,
                "result": result,
                "preview": preview,
            },
        )

    @humanize.group("background", invoke_without_command=True)
    @click.pass_context
    def humanize_background(ctx):
        """Debug a survey's background questions (thinking and image generation
        questions): how their runs went, and what the model was sent and returned.

        \b
        Examples:
          ep humanize background summary <uuid>
          ep humanize background runs <uuid> --failed
          ep humanize background run <uuid> <run-uuid>
        """
        if ctx.invoked_subcommand is None:
            output({
                "commands": ["summary", "runs", "run"],
                "help": "Use 'ep humanize background <command> --help' for details.",
            })

    @humanize_background.command("summary")
    @click.argument("human_survey_uuid")
    @click.option("--response", "response_uuid", default=None, help="Count only this response's runs.")
    @click.option("--question", "question_name", default=None, help="Count only this question's runs.")
    @click.option("--include-previews", is_flag=True, default=False, help="Also count runs from preview links.")
    def humanize_background_summary(human_survey_uuid, response_uuid, question_name, include_previews):
        """Get where a survey's background questions stand: runs by status,
        failures by error kind, retries and the latest failure, overall and per
        question.

        Start here, then list the failing runs with 'runs --failed'.
        """
        try:
            from edsl.coop import Coop

            output(
                Coop().get_human_survey_background_runs_summary(
                    human_survey_uuid,
                    response_uuid=response_uuid,
                    question_name=question_name,
                    include_previews=include_previews,
                )
            )
        except SystemExit:
            raise
        except Exception as e:
            error(
                "HUMANIZE_ERROR",
                str(e),
                suggestion="Check the human survey UUID and Expected Parrot API key.",
                exit_code=EXIT_REMOTE,
            )

    @humanize_background.command("runs")
    @click.argument("human_survey_uuid")
    @click.option("--after", default=None, help="Only runs after this one, e.g. the next_cursor from an earlier run.")
    @click.option("--limit", default=100, type=int, help="Rows per request, at most 200.")
    @click.option("--response", "response_uuid", default=None, help="Only this response's runs.")
    @click.option("--question", "question_name", default=None, help="Only this question's runs.")
    @click.option("--status", "status", multiple=True, type=click.Choice(["queued", "running", "succeeded", "failed", "timed_out", "abandoned"]), help="Only runs with this status. Repeat for several.")
    @click.option("--failed", "failed_only", is_flag=True, default=False, help="Only runs that ended without an answer (failed, timed_out, abandoned).")
    @click.option("--all", "fetch_all", is_flag=True, default=False, help="Fetch every row, not one batch. Requires --output.")
    @click.option("--output", "-o", "output_path", default=None, type=click.Path(dir_okay=False), help="Save rows to a .json or .jsonl file.")
    @click.option("--include-previews", is_flag=True, default=False, help="Also include runs from preview links, each marked is_preview.")
    def humanize_background_runs(human_survey_uuid, after, limit, response_uuid, question_name, status, failed_only, fetch_all, output_path, include_previews):
        """Get a survey's background-question runs, oldest first, retries
        included: the question, attempt, status, model, timing and, for a run that
        failed, its error. For the survey's owner, credits. For the prompts and
        the model's reply, use 'run'.

        Rows from preview links are left out unless --include-previews. Each result
        carries next_cursor: pass it back as --after, with the same filters, to get
        only newer runs.

        \b
        Examples:
          ep humanize background runs <uuid> --failed
          ep humanize background runs <uuid> --question classify_feedback --status timed_out
          ep humanize background runs <uuid> --all --output runs.jsonl
        """
        if failed_only and status:
            _humanize_usage_error("Pass --failed or --status, not both.")
        _humanize_rows(
            human_survey_uuid,
            key="runs",
            fetch_name="get_human_survey_background_runs",
            iterate_name="_iter_human_survey_background_run_batches",
            after=after,
            limit=limit,
            fetch_all=fetch_all,
            output_path=output_path,
            filters={
                "response_uuid": response_uuid,
                "question_name": question_name,
                "status": list(status) or None,
                "failed_only": failed_only,
                "include_previews": include_previews,
            },
        )

    @humanize_background.command("run")
    @click.argument("human_survey_uuid")
    @click.argument("run_uuid")
    def humanize_background_run(human_survey_uuid, run_uuid):
        """Get one background-question run in full: the prompts as sent, after
        piping, the files attached, the model and its parameters, the reply, the
        answer recorded, token usage and, for a run that failed, its error.

        \b
        Examples:
          ep humanize background run <uuid> <run-uuid>
        """
        try:
            from edsl.coop import Coop

            output(
                jsonable(
                    Coop().get_human_survey_background_run(human_survey_uuid, run_uuid)
                )
            )
        except SystemExit:
            raise
        except Exception as e:
            error(
                "HUMANIZE_ERROR",
                str(e),
                suggestion="Check the human survey UUID, the run UUID, and Expected Parrot API key.",
                exit_code=EXIT_REMOTE,
            )

    @humanize.command("custom-js-access")
    def humanize_custom_js_access():
        """Check whether your account may use custom JavaScript in a humanize schema."""
        try:
            from edsl.coop import Coop
            from edsl.coop.coop import noninteractive_requests

            # A bad key must be an error here, not a login prompt and a "no".
            with noninteractive_requests(), redirect_stdout(sys.stderr):
                allowed = Coop().get_custom_js_access()
            data = {"custom_js_allowed": allowed}
            if not allowed:
                data["next_step"] = (
                    "Custom JavaScript is available on approved accounts only. "
                    "Email info@expectedparrot.com to request access."
                )
            output(data)
        except SystemExit:
            raise
        except Exception as e:
            error(
                "HUMANIZE_ERROR",
                str(e),
                suggestion="Check your Expected Parrot API key with 'ep auth status'.",
                exit_code=EXIT_REMOTE,
            )

    @humanize.command("email-access")
    def humanize_email_access():
        """Check whether your account may email respondents from human surveys.

        Callbacks that only email you, the survey's owner, don't need approval.
        """
        try:
            from edsl.coop import Coop
            from edsl.coop.coop import noninteractive_requests

            # A bad key must be an error here, not a login prompt and a "no".
            with noninteractive_requests(), redirect_stdout(sys.stderr):
                allowed = Coop().get_humanize_email_access()
            data = {"email_allowed": allowed}
            if not allowed:
                data["next_step"] = (
                    "Emailing respondents is available on approved accounts only. "
                    "Email info@expectedparrot.com to request access. "
                    "Callbacks that only email you don't need approval."
                )
            output(data)
        except SystemExit:
            raise
        except Exception as e:
            error(
                "HUMANIZE_ERROR",
                str(e),
                suggestion="Check your Expected Parrot API key with 'ep auth status'.",
                exit_code=EXIT_REMOTE,
            )

    @humanize_schema.command("get")
    @click.argument("human_survey_uuid")
    @click.option("--out", "out_path", default=None, type=click.Path(), help="Write the schema to this file instead of stdout. Use a .json.gz suffix for gzip.")
    def humanize_schema_get(human_survey_uuid, out_path):
        """Get a deployed human survey's humanize schema."""
        try:
            from edsl.coop import Coop

            schema = Coop().get_human_survey_humanize_schema(human_survey_uuid)
            if out_path:
                output({
                    "human_survey_uuid": human_survey_uuid,
                    "saved": _write_json_schema(schema, out_path),
                })
            else:
                output(jsonable({"humanize_schema": schema}))
        except SystemExit:
            raise
        except Exception as e:
            error("HUMANIZE_ERROR", str(e), exit_code=EXIT_REMOTE)


    @humanize_schema.command("patch")
    @click.argument("human_survey_uuid")
    @click.option("--schema", "schema_path", required=True, type=click.Path(exists=True), help="Partial humanize schema JSON.")
    def humanize_schema_patch(human_survey_uuid, schema_path):
        """Patch a human survey humanize schema."""
        try:
            from edsl.coop import Coop

            output(jsonable(Coop().patch_human_survey_humanize_schema(
                human_survey_uuid,
                _read_json_or_gzip(schema_path),
            )))
        except SystemExit:
            raise
        except Exception as e:
            error("HUMANIZE_ERROR", str(e), exit_code=EXIT_REMOTE)


    @humanize_schema.command("set")
    @click.argument("human_survey_uuid")
    @click.option("--schema", "schema_path", default=None, type=click.Path(exists=True), help="Base or complete humanize schema JSON.")
    @click.option("--survey", "survey_path", default=None, type=click.Path(exists=True), help="Survey to validate direct controls against before patching.")
    @click.option("--validate/--no-validate", "validate_schema", default=True, help="Validate locally when --survey is provided.")
    @click.option("--optional", "optional_questions", multiple=True, help="Question to mark optional. Repeat or use 'all'.")
    @click.option("--required", "required_questions", multiple=True, help="Question to mark required. Repeat or use 'all'.")
    @click.option("--format", "format_specs", multiple=True, help="QUESTION=radio|dropdown|stars|input|thermometer|gauge. Repeat for multiple questions.")
    @click.option("--slider", "slider_specs", multiple=True, help="QUESTION:MIN:MAX:STEP numerical slider config. With --format thermometer or gauge, sets that format's bounds.")
    @click.option("--comment", "comment_specs", multiple=True, help="QUESTION=LABEL comment field. Repeat for multiple questions.")
    @click.option("--select-exact-answer", "exact_answer_specs", multiple=True, help="QUESTION=ANSWER multiple-choice attention check.")
    @click.option("--interview-mode", "interview_mode_specs", multiple=True, help="QUESTION=text|voice|both.")
    @click.option("--interview-role", "interview_role_specs", multiple=True, help="QUESTION=interviewer|interviewee. The AI asks or answers questions.")
    @click.option("--text-language", "text_language_specs", multiple=True, help="QUESTION=LANGUAGE for typed interviews. Use with --voice-language for both modes.")
    @click.option("--voice-language", "voice_language_specs", multiple=True, help="QUESTION=LANGUAGE for voice interviews.")
    @click.option("--interviewer-name", "interviewer_name_specs", multiple=True, help="QUESTION=NAME for text interviews.")
    @click.option("--end-interview-message", "end_message_specs", multiple=True, help="QUESTION=MESSAGE shown when a text interview ends.")
    @click.option("--end-policy", "end_policy_specs", multiple=True, help="QUESTION=respondent|interviewer_gated.")
    @click.option("--interview-complete-message", "complete_message_specs", multiple=True, help="QUESTION=MESSAGE for interviewer-gated completion.")
    @click.option("--checklist-item", "checklist_item_specs", multiple=True, help="QUESTION:ID:LABEL:INSTRUCTIONS checklist item.")
    @click.option("--checklist-hidden", "hidden_checklist_questions", multiple=True, help="Question whose checklist is hidden from participants.")
    @click.option("--checklist-visible", "visible_checklist_questions", multiple=True, help="Question whose checklist is visible to participants.")
    @click.option("--custom-css", "custom_css_path", default=None, type=click.Path(exists=True), help="Replace the deployed stylesheet. Target .edsl-question-text for prompt wording or .edsl-option-label for choice labels. See ep skills show edsl-human-survey-css.")
    @click.option("--javascript", "javascript_specs", multiple=True, help="QUESTION:HOOK=FILE, e.g. rating:question.ready=rating.js. Use this.getQuestionContainer() for the question and ep.log(eventName, payload) to record an event. Repeat for multiple questions.")
    @click.option("--clear-javascript", "clear_javascript_questions", multiple=True, help="Question whose JavaScript to remove. Repeat for multiple questions.")
    @click.option("--logo-asset", "logo_asset", default=None, help="Asset UUID to show as the survey's logo. Upload one with 'ep humanize assets upload'.")
    @click.option("--logo-file", "logo_file", default=None, type=click.Path(exists=True), help="Image to upload and use as the logo, in one step.")
    @click.option("--logo-alt", "logo_alt", default=None, help="Alt text naming the organization the logo identifies, e.g. \"Acme Research logo\".")
    @click.option("--logo-decorative", "logo_decorative", is_flag=True, default=False, help="Mark the logo decorative, rendering it with an empty alt.")
    @click.option("--logo-position", "logo_position", default=None, type=click.Choice(["left", "center", "right"]), help="Where the logo sits in the banner. Omit to leave it unchanged.")
    @click.option("--clear-logo", "clear_logo", is_flag=True, default=False, help="Remove the survey's logo.")
    @click.option("--back-button", is_flag=True, default=False, help="Enable Back navigation for respondents.")
    @click.option("--no-back-past", "no_back_past_questions", multiple=True, help="Question name where Back to earlier questions becomes unavailable. Later questions can still return here.")
    def humanize_schema_set(
        human_survey_uuid,
        schema_path,
        survey_path,
        validate_schema,
        optional_questions,
        required_questions,
        format_specs,
        slider_specs,
        comment_specs,
        exact_answer_specs,
        interview_mode_specs,
        interview_role_specs,
        voice_language_specs,
        text_language_specs,
        interviewer_name_specs,
        end_message_specs,
        end_policy_specs,
        complete_message_specs,
        checklist_item_specs,
        hidden_checklist_questions,
        visible_checklist_questions,
        custom_css_path,
        javascript_specs,
        clear_javascript_questions,
        logo_asset,
        logo_file,
        logo_alt,
        logo_decorative,
        logo_position,
        clear_logo,
        back_button,
        no_back_past_questions,
    ):
        """Patch a human survey schema from a file or direct CLI controls.

        \b
        Examples:
          ep humanize schema set <uuid> --schema humanize.json
          ep humanize schema set <uuid> --optional feedback --comment rating="Why?"
          ep humanize schema set <uuid> --survey survey.ep --format rating=dropdown
          ep humanize schema set <uuid> --javascript rating:question.ready=rating.js
          ep humanize schema set <uuid> --clear-javascript rating
        """
        if schema_path is None and not _has_humanize_schema_controls(
            optional_questions,
            required_questions,
            format_specs,
            slider_specs,
            comment_specs,
            exact_answer_specs,
            interview_mode_specs,
            interview_role_specs,
            voice_language_specs,
            text_language_specs,
            interviewer_name_specs,
            end_message_specs,
            end_policy_specs,
            complete_message_specs,
            checklist_item_specs,
            hidden_checklist_questions,
            visible_checklist_questions,
            custom_css_path,
            javascript_specs,
            clear_javascript_questions,
            logo_asset,
            logo_file,
            logo_alt,
            logo_decorative,
            logo_position,
            clear_logo,
            back_button,
            no_back_past_questions,
        ):
            error(
                "USAGE_ERROR",
                "Provide --schema or at least one direct schema control.",
                exit_code=EXIT_USAGE,
            )
        _validate_logo_flags(
            allow_logo_file=True,
            logo_asset=logo_asset,
            logo_file=logo_file,
            logo_alt=logo_alt,
            logo_decorative=logo_decorative,
            logo_position=logo_position,
            clear_logo=clear_logo,
        )
        try:
            from edsl.coop import Coop

            coop = Coop()
            if logo_file:
                _check_asset_file(logo_file)
                logo_asset = _PENDING_LOGO_ASSET_UUID

            survey = _load_survey_object(survey_path) if survey_path else None
            schema = _build_humanize_schema_from_controls(
                survey=survey,
                base_schema=_read_json_or_gzip(schema_path) if schema_path else None,
                optional_questions=optional_questions,
                required_questions=required_questions,
                format_specs=format_specs,
                slider_specs=slider_specs,
                comment_specs=comment_specs,
                exact_answer_specs=exact_answer_specs,
                interview_mode_specs=interview_mode_specs,
                interview_role_specs=interview_role_specs,
                voice_language_specs=voice_language_specs,
                text_language_specs=text_language_specs,
                interviewer_name_specs=interviewer_name_specs,
                end_message_specs=end_message_specs,
                end_policy_specs=end_policy_specs,
                complete_message_specs=complete_message_specs,
                checklist_item_specs=checklist_item_specs,
                hidden_checklist_questions=hidden_checklist_questions,
                visible_checklist_questions=visible_checklist_questions,
                custom_css_path=custom_css_path,
                javascript_specs=javascript_specs,
                clear_javascript_questions=clear_javascript_questions,
                logo_asset=logo_asset,
                logo_alt=logo_alt,
                logo_decorative=logo_decorative,
                logo_position=logo_position,
                clear_logo=clear_logo,
                back_button=back_button,
                no_back_past_questions=no_back_past_questions,
            )
            # The server merges this into the stored settings, so a stored
            # request_response has to be turned off, not left out.
            for entry in (schema.get("questions") or {}).values():
                if isinstance(entry, dict) and entry.get("optional") is False:
                    entry.setdefault("request_response", False)
            if survey is not None and validate_schema:
                _validate_humanize_schema(survey, _schema_for_local_validation(schema), survey_path)

            uploaded_asset = None
            if logo_file:
                uploaded_asset = coop.upload_human_survey_asset(logo_file)
                schema["survey"]["branding"]["logo"]["source"]["asset_uuid"] = (
                    uploaded_asset["uuid"]
                )
            try:
                result = jsonable(coop.patch_human_survey_humanize_schema(
                    human_survey_uuid,
                    schema,
                ))
            except Exception as e:
                if uploaded_asset is None or uploaded_asset.get("deduplicated"):
                    raise
                _report_retained_logo(e, uploaded_asset["uuid"])
            if isinstance(result, dict):
                result.setdefault(
                    "schema",
                    _apply_asset_substitutions(
                        schema, result.get("asset_substitutions") or {}
                    ),
                )
                result.setdefault("valid", bool(survey is not None and validate_schema))
                if uploaded_asset is not None:
                    result.setdefault("uploaded_assets", [jsonable(uploaded_asset)])
            output(result, _asset_substitution_warnings(result))
        except SystemExit:
            raise
        except Exception as e:
            error(
                "HUMANIZE_ERROR",
                str(e),
                suggestion=_asset_error_suggestion(str(e)),
                exit_code=EXIT_REMOTE,
            )


    @humanize_css.command("patch")
    @click.argument("human_survey_uuid")
    @click.option("--file", "css_path", default=None, type=click.Path(exists=True), help="CSS file to apply.")
    @click.option("--clear", is_flag=True, default=False, help="Clear existing custom CSS.")
    def humanize_css_patch(human_survey_uuid, css_path, clear):
        """Patch or clear human survey custom CSS."""
        if bool(css_path) == bool(clear):
            error(
                "USAGE_ERROR",
                "Provide exactly one of --file or --clear.",
                exit_code=EXIT_USAGE,
            )
        try:
            from edsl.coop import Coop

            css = None if clear else Path(css_path).read_text(encoding="utf-8")
            output(jsonable(Coop().patch_human_survey_css(human_survey_uuid, css)))
        except SystemExit:
            raise
        except Exception as e:
            error("HUMANIZE_ERROR", str(e), exit_code=EXIT_REMOTE)


    @humanize_assets.command("upload")
    @click.argument("path", type=click.Path(exists=True))
    def humanize_assets_upload(path):
        """Upload an image to your asset library.

        The asset is listed under the file's own name.

        \b
        Examples:
          ep humanize assets upload lab_logo.png
        """
        _check_asset_file(path)
        try:
            from edsl.coop import Coop

            output(jsonable(Coop().upload_human_survey_asset(path)))
        except SystemExit:
            raise
        except Exception as e:
            error(
                "HUMANIZE_ERROR",
                str(e),
                suggestion=_ASSET_FORMATS_SUGGESTION,
                exit_code=EXIT_REMOTE,
            )


    @humanize_assets.command("list")
    @click.option("--page", default=1, type=int, help="Page number.")
    @click.option("--page_size", default=10, type=int, help="Results per page (max 100).")
    def humanize_assets_list(page, page_size):
        """List the images in your asset library, newest first."""
        try:
            from edsl.coop import Coop

            result = Coop().list_human_survey_assets(page=page, page_size=page_size)
            assets = result.get("assets", []) if isinstance(result, dict) else []
            output({**jsonable(result), "returned_count": len(assets)})
        except SystemExit:
            raise
        except Exception as e:
            error("HUMANIZE_ERROR", str(e), exit_code=EXIT_REMOTE)


    @humanize_assets.command("get")
    @click.argument("asset_uuid")
    @click.option("--output", "-o", "output_path", default=None, type=click.Path(), help="Save the image to this path.")
    def humanize_assets_get(asset_uuid, output_path):
        """Get an asset's metadata and a signed download URL.

        Works for your own assets, and for those used by a survey you can view.
        """
        try:
            from edsl.coop import Coop

            asset = Coop().get_human_survey_asset(asset_uuid)
            data = jsonable(asset)
            if output_path:
                data["saved_to"] = asset.download(output_path)
            else:
                data["next_step"] = (
                    f"Save the image with: ep humanize assets get {asset_uuid} -o logo.png"
                )
            output(data)
        except SystemExit:
            raise
        except Exception as e:
            error(
                "HUMANIZE_ERROR",
                str(e),
                suggestion=_asset_error_suggestion(str(e)),
                exit_code=EXIT_REMOTE,
            )


    @humanize_assets.command("delete")
    @click.argument("asset_uuid")
    def humanize_assets_delete(asset_uuid):
        """Remove an image from your library.

        Surveys already using it keep showing it; used_by_human_surveys says how
        many do.
        """
        try:
            from edsl.coop import Coop

            output(jsonable(Coop().delete_human_survey_asset(asset_uuid)))
        except SystemExit:
            raise
        except Exception as e:
            error("HUMANIZE_ERROR", str(e), exit_code=EXIT_REMOTE)


    @humanize_agent_list.command("get")
    @click.argument("human_survey_uuid")
    def humanize_agent_list_get(human_survey_uuid):
        """Get a human survey agent list config."""
        try:
            from edsl.coop import Coop

            output(jsonable(Coop().get_human_survey_agent_list(human_survey_uuid)))
        except SystemExit:
            raise
        except Exception as e:
            error("HUMANIZE_ERROR", str(e), exit_code=EXIT_REMOTE)


    @humanize_agent_list.command("patch")
    @click.argument("human_survey_uuid")
    @click.option("--delivery_map", "delivery_map_path", default=None, type=click.Path(exists=True), help="Delivery map JSON.")
    @click.option("--anonymous/--not_anonymous", default=None, help="Set anonymous response mode.")
    @click.option("--allow_resubmit/--no_allow_resubmit", default=None, help="Set respondent resubmission mode.")
    def humanize_agent_list_patch(human_survey_uuid, delivery_map_path, anonymous, allow_resubmit):
        """Patch a human survey agent list config."""
        if delivery_map_path is None and anonymous is None and allow_resubmit is None:
            error(
                "USAGE_ERROR",
                "Provide at least one of --delivery_map, --anonymous/--not_anonymous, or --allow_resubmit/--no_allow_resubmit.",
                exit_code=EXIT_USAGE,
            )
        try:
            from edsl.coop import Coop

            delivery_map = _read_json_or_gzip(delivery_map_path) if delivery_map_path else None
            output(jsonable(Coop().patch_human_survey_agent_list(
                human_survey_uuid,
                delivery_map=delivery_map,
                anonymous=anonymous,
                allow_resubmit=allow_resubmit,
            )))
        except SystemExit:
            raise
        except Exception as e:
            error("HUMANIZE_ERROR", str(e), exit_code=EXIT_REMOTE)


    @humanize_agent_access.command("get")
    @click.argument("human_survey_uuid")
    def humanize_agent_access_get(human_survey_uuid):
        """Get a human survey's agent-access config."""
        try:
            from edsl.coop import Coop

            output(jsonable(Coop().get_human_survey_agent_access(human_survey_uuid)))
        except SystemExit:
            raise
        except Exception as e:
            error("HUMANIZE_ERROR", str(e), exit_code=EXIT_REMOTE)


    @humanize_agent_access.command("patch")
    @click.argument("human_survey_uuid")
    @click.option("--config", "config_path", default=None, type=click.Path(exists=True), help="Partial agent-access config JSON. The options below are applied on top of it.")
    @click.option("--enabled/--disabled", default=None, help="Whether the agent link accepts new attempts.")
    @click.option(
        "--participation_mode",
        type=click.Choice(["human_assisted", "authorized_context", "autonomous"]),
        default=None,
        help="Who produces the answers.",
    )
    @click.option("--instructions", default=None, help="Guidance for agents on the whole survey (at most 4,000 characters).")
    @click.option("--clear_instructions", is_flag=True, help="Remove the survey-wide instructions.")
    @click.option("--question_instructions", "question_instruction_specs", multiple=True, help="QUESTION=TEXT instructions for one question. Repeat for more.")
    @click.option("--clear_question", "cleared_questions", multiple=True, help="Remove one question's settings. Repeat for more.")
    @click.option("--survey", "survey_path", default=None, type=click.Path(exists=True), help="Survey .ep, JSON, or package directory, to check question names against before sending.")
    def humanize_agent_access_patch(
        human_survey_uuid,
        config_path,
        enabled,
        participation_mode,
        instructions,
        clear_instructions,
        question_instruction_specs,
        cleared_questions,
        survey_path,
    ):
        """Patch a human survey's agent-access config.

        The patch is deep-merged into the stored config: fields left out are
        unchanged, and a question set to null in question_settings has its settings
        removed. Build it from the options, from --config, or both. It's validated
        before it's sent; with --survey, question names are checked too.
        """
        if instructions is not None and clear_instructions:
            error(
                "USAGE_ERROR",
                "Use --instructions or --clear_instructions, not both.",
                exit_code=EXIT_USAGE,
            )
        patch = _read_json_or_gzip(config_path) if config_path else {}
        if not isinstance(patch, dict):
            error("USAGE_ERROR", "--config must hold a JSON object.", exit_code=EXIT_USAGE)
        if enabled is not None:
            patch["enabled"] = enabled
        if participation_mode is not None:
            patch["participation_mode"] = participation_mode
        if instructions is not None:
            patch["instructions"] = instructions
        if clear_instructions:
            patch["instructions"] = None
        # Merged into --config's question_settings only when a flag needs it; any
        # other value is left for validation to reject, not coerced here.
        if question_instruction_specs or cleared_questions:
            existing = patch.get("question_settings")
            if existing is not None and not isinstance(existing, dict):
                error(
                    "USAGE_ERROR",
                    "question_settings in --config must be a JSON object to combine it "
                    "with --question_instructions or --clear_question.",
                    exit_code=EXIT_USAGE,
                )
            question_settings = dict(existing or {})
            for spec in question_instruction_specs:
                question_name, separator, text = spec.partition("=")
                if not separator or not question_name or not text:
                    error(
                        "USAGE_ERROR",
                        f"--question_instructions must look like QUESTION=TEXT, got {spec!r}.",
                        exit_code=EXIT_USAGE,
                    )
                question_settings[question_name] = {"instructions": text}
            for question_name in cleared_questions:
                question_settings[question_name] = None
            patch["question_settings"] = question_settings
        if not patch:
            error(
                "USAGE_ERROR",
                "Provide at least one change: --config, --enabled/--disabled, "
                "--participation_mode, --instructions, --clear_instructions, "
                "--question_instructions, or --clear_question.",
                exit_code=EXIT_USAGE,
            )
        try:
            from edsl.coop.coop_agent_access import validate_agent_access_patch

            survey = _load_survey_object(survey_path) if survey_path else None
            validate_agent_access_patch(patch, survey)
        except SystemExit:
            raise
        except Exception as e:
            error(
                "VALIDATION_ERROR",
                str(e),
                suggestion="Check the option values, and that each question name is in the survey.",
                exit_code=EXIT_VALIDATION,
            )
        try:
            from edsl.coop import Coop

            output(jsonable(Coop().patch_human_survey_agent_access(human_survey_uuid, patch)))
        except SystemExit:
            raise
        except Exception as e:
            error("HUMANIZE_ERROR", str(e), exit_code=EXIT_REMOTE)


    @humanize_deliveries.command("list")
    @click.argument("human_survey_uuid")
    @click.option("--page", default=1, type=int, help="Page number.")
    @click.option("--page_size", default=50, type=int, help="Results per page.")
    def humanize_deliveries_list(human_survey_uuid, page, page_size):
        """List human survey deliveries."""
        try:
            from edsl.coop import Coop

            output(jsonable(Coop().list_human_survey_deliveries(
                human_survey_uuid,
                page=page,
                page_size=page_size,
            )))
        except SystemExit:
            raise
        except Exception as e:
            error("HUMANIZE_ERROR", str(e), exit_code=EXIT_REMOTE)


    @humanize_deliveries.command("create")
    @click.argument("human_survey_uuid")
    @click.option("--name", required=True, help="Delivery job name.")
    @click.option("--routes", "routes_path", default=None, type=click.Path(exists=True), help="Routes JSON list.")
    @click.option("--owner-email-template", default=None, type=click.Choice(["owner_response_received", "owner_transcript"]), help="Create an owner email route with this built-in template.")
    @click.option("--respondent-email-template", default=None, type=click.Choice(["respondent_invitation", "respondent_transcript"]), help="Create a respondent email route with this built-in template.")
    @click.option("--template_file", default=None, type=click.Path(exists=True), help="Inline HTML template file for a respondent email route.")
    @click.option("--respondent_filter", "respondent_filter_path", default=None, type=click.Path(exists=True), help="Respondent filter JSON for respondent email route.")
    @click.option("--subject", default=None, help="Email subject for generated route.")
    def humanize_deliveries_create(
        human_survey_uuid,
        name,
        routes_path,
        owner_email_template,
        respondent_email_template,
        template_file,
        respondent_filter_path,
        subject,
    ):
        """Create a human survey delivery."""
        try:
            from edsl.coop import Coop

            output(jsonable(Coop().create_human_survey_delivery(
                human_survey_uuid,
                name=name,
                routes=_build_routes_input(
                    routes_path,
                    owner_email_template,
                    respondent_email_template,
                    template_file,
                    respondent_filter_path,
                    subject,
                ),
            )))
        except SystemExit:
            raise
        except Exception as e:
            error("HUMANIZE_ERROR", str(e), exit_code=EXIT_REMOTE)


    @humanize_deliveries.command("get")
    @click.argument("human_survey_uuid")
    @click.argument("delivery_uuid")
    def humanize_deliveries_get(human_survey_uuid, delivery_uuid):
        """Get a human survey delivery."""
        try:
            from edsl.coop import Coop

            output(jsonable(Coop().get_human_survey_delivery(human_survey_uuid, delivery_uuid)))
        except SystemExit:
            raise
        except Exception as e:
            error("HUMANIZE_ERROR", str(e), exit_code=EXIT_REMOTE)


    @humanize_deliveries.command("tasks")
    @click.argument("human_survey_uuid")
    @click.argument("delivery_uuid")
    @click.option("--page", default=1, type=int, help="Page number.")
    @click.option("--page_size", default=50, type=int, help="Results per page.")
    def humanize_deliveries_tasks(human_survey_uuid, delivery_uuid, page, page_size):
        """List human survey delivery tasks."""
        try:
            from edsl.coop import Coop

            output(jsonable(Coop().list_human_survey_delivery_tasks(
                human_survey_uuid,
                delivery_uuid,
                page=page,
                page_size=page_size,
            )))
        except SystemExit:
            raise
        except Exception as e:
            error("HUMANIZE_ERROR", str(e), exit_code=EXIT_REMOTE)


    @humanize_deliveries.command("task")
    @click.argument("human_survey_uuid")
    @click.argument("task_uuid")
    def humanize_deliveries_task(human_survey_uuid, task_uuid):
        """Get a human survey delivery task."""
        try:
            from edsl.coop import Coop

            output(jsonable(Coop().get_human_survey_delivery_task(human_survey_uuid, task_uuid)))
        except SystemExit:
            raise
        except Exception as e:
            error("HUMANIZE_ERROR", str(e), exit_code=EXIT_REMOTE)


    @humanize_deliveries.command("wait")
    @click.argument("human_survey_uuid")
    @click.argument("delivery_uuid")
    @click.option("--poll_interval", default=2.0, type=float, help="Seconds between delivery status checks.")
    @click.option("--timeout", default=None, type=float, help="Maximum seconds to wait.")
    def humanize_deliveries_wait(human_survey_uuid, delivery_uuid, poll_interval, timeout):
        """Poll a delivery until it reaches a terminal status."""
        if poll_interval <= 0:
            error("USAGE_ERROR", "--poll_interval must be greater than 0.", exit_code=EXIT_USAGE)
        if timeout is not None and timeout <= 0:
            error("USAGE_ERROR", "--timeout must be greater than 0.", exit_code=EXIT_USAGE)
        try:
            from edsl.coop import Coop

            coop = Coop()
            output(_wait_for_humanize_delivery(
                coop,
                human_survey_uuid,
                delivery_uuid,
                poll_interval=poll_interval,
                timeout=timeout,
            ))
        except SystemExit:
            raise
        except Exception as e:
            error("HUMANIZE_ERROR", str(e), exit_code=EXIT_REMOTE)


    @humanize_schedules.command("list")
    @click.argument("human_survey_uuid")
    @click.option("--page", default=1, type=int, help="Page number.")
    @click.option("--page_size", default=50, type=int, help="Results per page.")
    def humanize_schedules_list(human_survey_uuid, page, page_size):
        """List human survey schedules."""
        try:
            from edsl.coop import Coop

            output(jsonable(Coop().list_human_survey_schedules(
                human_survey_uuid,
                page=page,
                page_size=page_size,
            )))
        except SystemExit:
            raise
        except Exception as e:
            error("HUMANIZE_ERROR", str(e), exit_code=EXIT_REMOTE)


    @humanize_schedules.command("get")
    @click.argument("human_survey_uuid")
    @click.argument("schedule_uuid")
    def humanize_schedules_get(human_survey_uuid, schedule_uuid):
        """Get a human survey schedule."""
        try:
            from edsl.coop import Coop

            output(jsonable(Coop().get_human_survey_schedule(human_survey_uuid, schedule_uuid)))
        except SystemExit:
            raise
        except Exception as e:
            error("HUMANIZE_ERROR", str(e), exit_code=EXIT_REMOTE)


    @humanize_schedules.command("create-one-time")
    @click.argument("human_survey_uuid")
    @click.option("--name", required=True, help="Schedule name.")
    @click.option("--run_at", required=True, help="ISO 8601 run time.")
    @click.option("--routes", "routes_path", default=None, type=click.Path(exists=True), help="Routes JSON list.")
    @click.option("--owner-email-template", default=None, type=click.Choice(["owner_response_received", "owner_transcript"]), help="Create an owner email route with this built-in template.")
    @click.option("--respondent-email-template", default=None, type=click.Choice(["respondent_invitation", "respondent_transcript"]), help="Create a respondent email route with this built-in template.")
    @click.option("--template_file", default=None, type=click.Path(exists=True), help="Inline HTML template file for a respondent email route.")
    @click.option("--respondent_filter", "respondent_filter_path", default=None, type=click.Path(exists=True), help="Respondent filter JSON for respondent email route.")
    @click.option("--subject", default=None, help="Email subject for generated route.")
    def humanize_schedules_create_one_time(
        human_survey_uuid,
        name,
        run_at,
        routes_path,
        owner_email_template,
        respondent_email_template,
        template_file,
        respondent_filter_path,
        subject,
    ):
        """Create a one-time human survey schedule."""
        try:
            from edsl.coop import Coop

            output(jsonable(Coop().create_human_survey_one_time_schedule(
                human_survey_uuid,
                name=name,
                run_at=run_at,
                routes=_build_routes_input(
                    routes_path,
                    owner_email_template,
                    respondent_email_template,
                    template_file,
                    respondent_filter_path,
                    subject,
                ),
            )))
        except SystemExit:
            raise
        except Exception as e:
            error("HUMANIZE_ERROR", str(e), exit_code=EXIT_REMOTE)


    @humanize_schedules.command("create-cron")
    @click.argument("human_survey_uuid")
    @click.option("--name", required=True, help="Schedule name.")
    @click.option("--cron_expression", required=True, help="Cron expression.")
    @click.option("--timezone", required=True, help="IANA timezone.")
    @click.option("--max_jobs", default=None, type=int, help="Stop after this many jobs.")
    @click.option("--deadline", default=None, help="ISO 8601 deadline.")
    @click.option("--start_at", default=None, help="ISO 8601 start time.")
    @click.option("--routes", "routes_path", default=None, type=click.Path(exists=True), help="Routes JSON list.")
    @click.option("--owner-email-template", default=None, type=click.Choice(["owner_response_received", "owner_transcript"]), help="Create an owner email route with this built-in template.")
    @click.option("--respondent-email-template", default=None, type=click.Choice(["respondent_invitation", "respondent_transcript"]), help="Create a respondent email route with this built-in template.")
    @click.option("--template_file", default=None, type=click.Path(exists=True), help="Inline HTML template file for a respondent email route.")
    @click.option("--respondent_filter", "respondent_filter_path", default=None, type=click.Path(exists=True), help="Respondent filter JSON for respondent email route.")
    @click.option("--subject", default=None, help="Email subject for generated route.")
    def humanize_schedules_create_cron(
        human_survey_uuid,
        name,
        cron_expression,
        timezone,
        max_jobs,
        deadline,
        start_at,
        routes_path,
        owner_email_template,
        respondent_email_template,
        template_file,
        respondent_filter_path,
        subject,
    ):
        """Create a cron human survey schedule."""
        try:
            from edsl.coop import Coop

            output(jsonable(Coop().create_human_survey_cron_schedule(
                human_survey_uuid,
                name=name,
                cron_expression=cron_expression,
                timezone=timezone,
                max_jobs=max_jobs,
                deadline=deadline,
                start_at=start_at,
                routes=_build_routes_input(
                    routes_path,
                    owner_email_template,
                    respondent_email_template,
                    template_file,
                    respondent_filter_path,
                    subject,
                ),
            )))
        except SystemExit:
            raise
        except Exception as e:
            error("HUMANIZE_ERROR", str(e), exit_code=EXIT_REMOTE)


    @humanize_schedules.command("update-one-time")
    @click.argument("human_survey_uuid")
    @click.argument("schedule_uuid")
    @click.option("--run_at", required=True, help="ISO 8601 run time.")
    def humanize_schedules_update_one_time(human_survey_uuid, schedule_uuid, run_at):
        """Update a one-time human survey schedule."""
        try:
            from edsl.coop import Coop

            output(jsonable(Coop().update_human_survey_one_time_schedule(
                human_survey_uuid,
                schedule_uuid,
                run_at=run_at,
            )))
        except SystemExit:
            raise
        except Exception as e:
            error("HUMANIZE_ERROR", str(e), exit_code=EXIT_REMOTE)


    @humanize_schedules.command("update-cron")
    @click.argument("human_survey_uuid")
    @click.argument("schedule_uuid")
    @click.option("--cron_expression", default=None, help="Cron expression.")
    @click.option("--timezone", default=None, help="IANA timezone.")
    @click.option("--max_jobs", default=None, type=int, help="Stop after this many jobs.")
    @click.option("--deadline", default=None, help="ISO 8601 deadline.")
    @click.option("--start_at", default=None, help="ISO 8601 start time.")
    def humanize_schedules_update_cron(human_survey_uuid, schedule_uuid, cron_expression, timezone, max_jobs, deadline, start_at):
        """Update a cron human survey schedule."""
        try:
            from edsl.coop import Coop

            output(jsonable(Coop().update_human_survey_cron_schedule(
                human_survey_uuid,
                schedule_uuid,
                cron_expression=cron_expression,
                timezone=timezone,
                max_jobs=max_jobs,
                deadline=deadline,
                start_at=start_at,
            )))
        except SystemExit:
            raise
        except Exception as e:
            error("HUMANIZE_ERROR", str(e), exit_code=EXIT_REMOTE)


    @humanize_schedules.command("activate")
    @click.argument("human_survey_uuid")
    @click.argument("schedule_uuid")
    def humanize_schedules_activate(human_survey_uuid, schedule_uuid):
        """Activate a human survey schedule."""
        _set_humanize_schedule_active(human_survey_uuid, schedule_uuid, True)


    @humanize_schedules.command("deactivate")
    @click.argument("human_survey_uuid")
    @click.argument("schedule_uuid")
    def humanize_schedules_deactivate(human_survey_uuid, schedule_uuid):
        """Deactivate a human survey schedule."""
        _set_humanize_schedule_active(human_survey_uuid, schedule_uuid, False)


    @humanize_schedules.command("delete")
    @click.argument("human_survey_uuid")
    @click.argument("schedule_uuid")
    def humanize_schedules_delete(human_survey_uuid, schedule_uuid):
        """Delete a human survey schedule."""
        try:
            from edsl.coop import Coop

            output(jsonable(Coop().delete_human_survey_schedule(human_survey_uuid, schedule_uuid)))
        except SystemExit:
            raise
        except Exception as e:
            error("HUMANIZE_ERROR", str(e), exit_code=EXIT_REMOTE)


    @humanize_schedules.command("route-add")
    @click.argument("human_survey_uuid")
    @click.argument("schedule_uuid")
    @click.option("--route", "route_path", default=None, type=click.Path(exists=True), help="Route JSON object.")
    @click.option("--owner-email-template", default=None, type=click.Choice(["owner_response_received", "owner_transcript"]), help="Create an owner email route with this built-in template.")
    @click.option("--respondent-email-template", default=None, type=click.Choice(["respondent_invitation", "respondent_transcript"]), help="Create a respondent email route with this built-in template.")
    @click.option("--template_file", default=None, type=click.Path(exists=True), help="Inline HTML template file for a respondent email route.")
    @click.option("--respondent_filter", "respondent_filter_path", default=None, type=click.Path(exists=True), help="Respondent filter JSON for respondent email route.")
    @click.option("--subject", default=None, help="Email subject for generated route.")
    def humanize_schedules_route_add(
        human_survey_uuid,
        schedule_uuid,
        route_path,
        owner_email_template,
        respondent_email_template,
        template_file,
        respondent_filter_path,
        subject,
    ):
        """Add a route to a human survey schedule."""
        try:
            from edsl.coop import Coop

            output(jsonable(Coop().add_human_survey_schedule_route(
                human_survey_uuid,
                schedule_uuid,
                _build_route_input(
                    route_path,
                    owner_email_template,
                    respondent_email_template,
                    template_file,
                    respondent_filter_path,
                    subject,
                ),
            )))
        except SystemExit:
            raise
        except Exception as e:
            error("HUMANIZE_ERROR", str(e), exit_code=EXIT_REMOTE)


    @humanize_schedules.command("route-delete")
    @click.argument("human_survey_uuid")
    @click.argument("schedule_uuid")
    @click.argument("route_uuid")
    def humanize_schedules_route_delete(human_survey_uuid, schedule_uuid, route_uuid):
        """Delete a route from a human survey schedule."""
        try:
            from edsl.coop import Coop

            output(jsonable(Coop().delete_human_survey_schedule_route(
                human_survey_uuid,
                schedule_uuid,
                route_uuid,
            )))
        except SystemExit:
            raise
        except Exception as e:
            error("HUMANIZE_ERROR", str(e), exit_code=EXIT_REMOTE)


    @humanize_schedules.command("route-patch-respondent-email")
    @click.argument("human_survey_uuid")
    @click.argument("schedule_uuid")
    @click.argument("route_uuid")
    @click.option("--template_file", default=None, type=click.Path(exists=True), help="HTML email template file.")
    @click.option("--respondent_filter", "respondent_filter_path", default=None, type=click.Path(exists=True), help="Respondent filter JSON.")
    @click.option("--subject", default=None, help="Email subject.")
    def humanize_schedules_route_patch_respondent_email(human_survey_uuid, schedule_uuid, route_uuid, template_file, respondent_filter_path, subject):
        """Patch a respondent email route on a human survey schedule."""
        try:
            from edsl.coop import Coop

            output(jsonable(Coop().patch_human_survey_schedule_respondent_email_route(
                human_survey_uuid,
                schedule_uuid,
                route_uuid,
                delivery_template=_read_optional_text(template_file),
                respondent_filter=_read_json_or_gzip(respondent_filter_path) if respondent_filter_path else None,
                subject=subject,
            )))
        except SystemExit:
            raise
        except Exception as e:
            error("HUMANIZE_ERROR", str(e), exit_code=EXIT_REMOTE)


    @humanize_callbacks.command("list")
    @click.argument("human_survey_uuid")
    @click.option("--page", default=1, type=int, help="Page number.")
    @click.option("--page_size", default=50, type=int, help="Results per page.")
    def humanize_callbacks_list(human_survey_uuid, page, page_size):
        """List human survey callbacks."""
        try:
            from edsl.coop import Coop

            output(jsonable(Coop().list_human_survey_callbacks(
                human_survey_uuid,
                page=page,
                page_size=page_size,
            )))
        except SystemExit:
            raise
        except Exception as e:
            error("HUMANIZE_ERROR", str(e), exit_code=EXIT_REMOTE)


    @humanize_callbacks.command("create")
    @click.argument("human_survey_uuid")
    @click.option("--name", required=True, help="Callback name.")
    @click.option("--type", "callback_type", help="Callback event type: human_survey_respondent.started, human_survey_respondent.completed, human_survey_respondent.response_submitted, human_survey.response_submitted or human_survey.answer_matched. Defaults to human_survey.answer_matched with --question; use human_survey.response_submitted to check the final answer.")
    @click.option("--callback-url", "--webhook-url", multiple=True, help="POST matching events to this HTTPS URL. Repeat for multiple destinations.")
    @click.option("--question", help="Question name for an answer callback.")
    @click.option("--equals", help="Match this exact answer.")
    @click.option("--contains", help="Match a list answer containing this exact member.")
    @click.option("--json-value", is_flag=True, help="Parse the match value as a JSON scalar (e.g. 1 or false).")
    @click.option("--routes", "routes_path", default=None, type=click.Path(exists=True), help="Routes JSON list.")
    @click.option("--max_fires", default=None, type=int, help="Maximum callback fires.")
    @click.option("--owner-email-template", default=None, type=click.Choice(["owner_response_received", "owner_transcript", "owner_response_summary", "owner_answer_matched"]), help="Create an owner email route with this built-in template. owner_response_summary needs --summary.")
    @click.option("--summary", is_flag=True, help="Add an AI summary of the response to the owner email. Uses credits. Only for callbacks that fire on submission.")
    @click.option("--respondent-email-template", default=None, type=click.Choice(["respondent_invitation", "respondent_transcript"]), help="Create a respondent email route with this built-in template.")
    @click.option("--template_file", default=None, type=click.Path(exists=True), help="Inline HTML template file for a respondent email route.")
    @click.option("--respondent_filter", "respondent_filter_path", default=None, type=click.Path(exists=True), help="Respondent filter JSON for respondent email route.")
    @click.option("--subject", default=None, help="Email subject for generated route.")
    def humanize_callbacks_create(
        human_survey_uuid,
        name,
        callback_type,
        callback_url, question, equals, contains, json_value,
        routes_path,
        max_fires,
        owner_email_template,
        summary,
        respondent_email_template,
        template_file,
        respondent_filter_path,
        subject,
    ):
        """Create a human survey callback."""
        try:
            from edsl.coop import Coop

            condition_options = {}
            match_requested = any(option is not None for option in (question, equals, contains))
            if match_requested or json_value or callback_type == "human_survey.answer_matched":
                if callback_type not in (None, "human_survey.answer_matched", "human_survey.response_submitted"):
                    _humanize_usage_error(
                        "Answer conditions require --type human_survey.answer_matched "
                        "or human_survey.response_submitted."
                    )
                if not question or (equals is None) == (contains is None):
                    _humanize_usage_error("Supply --question and exactly one of --equals or --contains.")
                from edsl.coop.coop_humanize_notifications import AnswerCondition

                callback_type = callback_type or "human_survey.answer_matched"
                raw = equals if equals is not None else contains
                try:
                    condition = AnswerCondition(
                        question_name=question,
                        operator="equals" if equals is not None else "contains",
                        value=json.loads(raw) if json_value else raw,
                    )
                except ValueError as exc:
                    _humanize_usage_error(str(exc))
                condition_options["answer_condition"] = condition.model_dump()
                if not callback_url and not routes_path and not owner_email_template:
                    owner_email_template = "owner_answer_matched"
            elif not callback_type:
                _humanize_usage_error("Supply --type or an answer condition.")

            routes = _build_routes_input(
                routes_path,
                owner_email_template,
                respondent_email_template,
                template_file,
                respondent_filter_path,
                subject,
                summary=summary,
            )
            if callback_url:
                routes = list(routes or [])
                routes.extend({"channel": "webhook", "subtype": "endpoint", "url": url} for url in callback_url)

            output(jsonable(Coop().create_human_survey_callback(
                human_survey_uuid,
                name=name,
                callback_type=callback_type,
                routes=routes,
                max_fires=max_fires,
                **condition_options,
            )))
        except SystemExit:
            raise
        except Exception as e:
            error("HUMANIZE_ERROR", str(e), exit_code=EXIT_REMOTE)


    @humanize_callbacks.command("get")
    @click.argument("human_survey_uuid")
    @click.argument("callback_uuid")
    def humanize_callbacks_get(human_survey_uuid, callback_uuid):
        """Get a human survey callback."""
        try:
            from edsl.coop import Coop

            output(jsonable(Coop().get_human_survey_callback(human_survey_uuid, callback_uuid)))
        except SystemExit:
            raise
        except Exception as e:
            error("HUMANIZE_ERROR", str(e), exit_code=EXIT_REMOTE)


    @humanize_callbacks.command("patch")
    @click.argument("human_survey_uuid")
    @click.argument("callback_uuid")
    @click.option("--name", default=None, help="New callback name.")
    def humanize_callbacks_patch(human_survey_uuid, callback_uuid, name):
        """Patch a human survey callback."""
        try:
            from edsl.coop import Coop

            output(jsonable(Coop().patch_human_survey_callback(
                human_survey_uuid,
                callback_uuid,
                name=name,
            )))
        except SystemExit:
            raise
        except Exception as e:
            error("HUMANIZE_ERROR", str(e), exit_code=EXIT_REMOTE)


    @humanize_callbacks.command("activate")
    @click.argument("human_survey_uuid")
    @click.argument("callback_uuid")
    def humanize_callbacks_activate(human_survey_uuid, callback_uuid):
        """Activate a human survey callback."""
        _set_humanize_callback_active(human_survey_uuid, callback_uuid, True)


    @humanize_callbacks.command("deactivate")
    @click.argument("human_survey_uuid")
    @click.argument("callback_uuid")
    def humanize_callbacks_deactivate(human_survey_uuid, callback_uuid):
        """Deactivate a human survey callback."""
        _set_humanize_callback_active(human_survey_uuid, callback_uuid, False)


    @humanize_callbacks.command("delete")
    @click.argument("human_survey_uuid")
    @click.argument("callback_uuid")
    def humanize_callbacks_delete(human_survey_uuid, callback_uuid):
        """Delete a human survey callback."""
        try:
            from edsl.coop import Coop

            output(jsonable(Coop().delete_human_survey_callback(human_survey_uuid, callback_uuid)))
        except SystemExit:
            raise
        except Exception as e:
            error("HUMANIZE_ERROR", str(e), exit_code=EXIT_REMOTE)


    @humanize_callbacks.command("route-add")
    @click.argument("human_survey_uuid")
    @click.argument("callback_uuid")
    @click.option("--callback-url", "--webhook-url", help="Add a webhook destination for this callback.")
    @click.option("--route", "route_path", default=None, type=click.Path(exists=True), help="Route JSON object.")
    @click.option("--owner-email-template", default=None, type=click.Choice(["owner_response_received", "owner_transcript", "owner_response_summary", "owner_answer_matched"]), help="Create an owner email route with this built-in template. owner_response_summary needs --summary.")
    @click.option("--summary", is_flag=True, help="Add an AI summary of the response to the owner email. Uses credits. Only for callbacks that fire on submission.")
    @click.option("--respondent-email-template", default=None, type=click.Choice(["respondent_invitation", "respondent_transcript"]), help="Create a respondent email route with this built-in template.")
    @click.option("--template_file", default=None, type=click.Path(exists=True), help="Inline HTML template file for a respondent email route.")
    @click.option("--respondent_filter", "respondent_filter_path", default=None, type=click.Path(exists=True), help="Respondent filter JSON for respondent email route.")
    @click.option("--subject", default=None, help="Email subject for generated route.")
    def humanize_callbacks_route_add(
        human_survey_uuid,
        callback_uuid,
        callback_url,
        route_path,
        owner_email_template,
        summary,
        respondent_email_template,
        template_file,
        respondent_filter_path,
        subject,
    ):
        """Add a route to a human survey callback."""
        try:
            from edsl.coop import Coop

            if callback_url is not None:
                if any((route_path, owner_email_template, respondent_email_template, template_file, respondent_filter_path, subject, summary)):
                    _humanize_usage_error("Add one destination at a time with route-add.")
                route = {"channel": "webhook", "subtype": "endpoint", "url": callback_url}
            else:
                route = _build_route_input(route_path, owner_email_template, respondent_email_template,
                                           template_file, respondent_filter_path, subject,
                                           summary=summary)

            output(jsonable(Coop().add_human_survey_callback_route(human_survey_uuid, callback_uuid, route)))
        except SystemExit:
            raise
        except Exception as e:
            error("HUMANIZE_ERROR", str(e), exit_code=EXIT_REMOTE)


    @humanize_callbacks.command("route-delete")
    @click.argument("human_survey_uuid")
    @click.argument("callback_uuid")
    @click.argument("route_uuid")
    def humanize_callbacks_route_delete(human_survey_uuid, callback_uuid, route_uuid):
        """Delete a route from a human survey callback."""
        try:
            from edsl.coop import Coop

            output(jsonable(Coop().delete_human_survey_callback_route(
                human_survey_uuid,
                callback_uuid,
                route_uuid,
            )))
        except SystemExit:
            raise
        except Exception as e:
            error("HUMANIZE_ERROR", str(e), exit_code=EXIT_REMOTE)


    @humanize_callbacks.command("route-patch-respondent-email")
    @click.argument("human_survey_uuid")
    @click.argument("callback_uuid")
    @click.argument("route_uuid")
    @click.option("--template_file", default=None, type=click.Path(exists=True), help="HTML email template file.")
    @click.option("--respondent_filter", "respondent_filter_path", default=None, type=click.Path(exists=True), help="Respondent filter JSON.")
    @click.option("--subject", default=None, help="Email subject.")
    def humanize_callbacks_route_patch_respondent_email(human_survey_uuid, callback_uuid, route_uuid, template_file, respondent_filter_path, subject):
        """Patch a respondent email route on a human survey callback."""
        try:
            from edsl.coop import Coop

            output(jsonable(Coop().patch_human_survey_callback_respondent_email_route(
                human_survey_uuid,
                callback_uuid,
                route_uuid,
                delivery_template=_read_optional_text(template_file),
                respondent_filter=_read_json_or_gzip(respondent_filter_path) if respondent_filter_path else None,
                subject=subject,
            )))
        except SystemExit:
            raise
        except Exception as e:
            error("HUMANIZE_ERROR", str(e), exit_code=EXIT_REMOTE)


    def _set_humanize_schedule_active(human_survey_uuid, schedule_uuid, is_active):
        try:
            from edsl.coop import Coop

            output(jsonable(Coop().set_human_survey_schedule_active(
                human_survey_uuid,
                schedule_uuid,
                is_active,
            )))
        except SystemExit:
            raise
        except Exception as e:
            error("HUMANIZE_ERROR", str(e), exit_code=EXIT_REMOTE)


    def _set_humanize_callback_active(human_survey_uuid, callback_uuid, is_active):
        try:
            from edsl.coop import Coop

            output(jsonable(Coop().set_human_survey_callback_active(
                human_survey_uuid,
                callback_uuid,
                is_active,
            )))
        except SystemExit:
            raise
        except Exception as e:
            error("HUMANIZE_ERROR", str(e), exit_code=EXIT_REMOTE)


    @humanize.command("create")
    @click.option("--survey", "survey_path", default=None, type=click.Path(exists=True), help="Survey .ep, JSON, or package directory.")
    @click.option("--jobs", "jobs_path", default=None, type=click.Path(exists=True), help="Jobs .ep, JSON, or package directory.")
    @click.option("--name", "human_survey_name", default="New survey", help="Human survey name.")
    @click.option("--schema", "schema_path", default=None, type=click.Path(exists=True), help="Humanize schema JSON.")
    @click.option("--scenario_list", "scenario_list_path", default=None, type=click.Path(exists=True), help="ScenarioList .ep, JSON, or package directory.")
    @click.option("--scenario_method", default=None, type=click.Choice(["randomize", "loop", "single_scenario", "ordered", "balanced"]), help="Scenario assignment method.")
    @click.option("--agent_list", "--persona_list", "--persona-list", "--personas", "agent_list_path", default=None, type=click.Path(exists=True), help="AgentList or PersonaList .ep, JSON, or package directory.")
    @click.option("--survey_description", default=None, help="Description for uploaded survey.")
    @click.option("--survey_alias", default=None, help="Alias for uploaded survey.")
    @click.option("--survey_visibility", default="private", help="private, public, or unlisted.")
    @click.option("--scenario_list_description", default=None, help="Description for uploaded scenario list.")
    @click.option("--scenario_list_alias", default=None, help="Alias for uploaded scenario list.")
    @click.option("--scenario_list_visibility", default="private", help="private, public, or unlisted.")
    @click.option("--agent_list_description", "--persona_list_description", default=None, help="Description for uploaded respondent list.")
    @click.option("--agent_list_alias", "--persona_list_alias", default=None, help="Alias for uploaded respondent list.")
    @click.option("--agent_list_visibility", "--persona_list_visibility", default="private", help="private, public, or unlisted.")
    @click.option("--delivery_map", "delivery_map_path", default=None, type=click.Path(exists=True), help="Delivery map JSON.")
    def humanize_create(
        survey_path,
        jobs_path,
        human_survey_name,
        schema_path,
        scenario_list_path,
        scenario_method,
        agent_list_path,
        survey_description,
        survey_alias,
        survey_visibility,
        scenario_list_description,
        scenario_list_alias,
        scenario_list_visibility,
        agent_list_description,
        agent_list_alias,
        agent_list_visibility,
        delivery_map_path,
    ):
        """Create a human survey."""
        if bool(survey_path) == bool(jobs_path):
            error(
                "USAGE_ERROR",
                "Provide exactly one of --survey or --jobs.",
                exit_code=EXIT_USAGE,
            )
        if scenario_list_path and not scenario_method:
            error(
                "USAGE_ERROR",
                "--scenario_list and --scenario_method must be supplied together.",
                exit_code=EXIT_USAGE,
            )
        if scenario_method and not (scenario_list_path or jobs_path):
            error(
                "USAGE_ERROR",
                "--scenario_method requires --scenario_list or --jobs.",
                exit_code=EXIT_USAGE,
            )
        if jobs_path and (scenario_list_path or agent_list_path):
            error(
                "USAGE_ERROR",
                "--scenario_list and --agent_list cannot be used with --jobs.",
                suggestion="Include scenarios and agents in the Jobs object instead.",
                exit_code=EXIT_USAGE,
            )

        try:
            from edsl.coop import Coop

            humanize_schema_data = _read_json_or_gzip(schema_path) if schema_path else None
            delivery_map_data = _read_json_or_gzip(delivery_map_path) if delivery_map_path else None

            if jobs_path:
                jobs_obj = _load_jobs_object(jobs_path)
                if len(jobs_obj.models) > 0:
                    error(
                        "VALIDATION_ERROR",
                        "Humanize does not support Jobs with models.",
                        exit_code=EXIT_VALIDATION,
                    )
                survey = jobs_obj.survey
                agent_list = jobs_obj.agents if len(jobs_obj.agents) > 0 else None
                scenario_list = jobs_obj.scenarios if len(jobs_obj.scenarios) > 0 else None
                if scenario_list is not None and scenario_method is None:
                    error(
                        "USAGE_ERROR",
                        "Jobs with scenarios require --scenario_method.",
                        exit_code=EXIT_USAGE,
                    )
                if scenario_list is None and scenario_method is not None:
                    error(
                        "USAGE_ERROR",
                        "--scenario_method requires scenarios in the Jobs object.",
                        exit_code=EXIT_USAGE,
                    )
            else:
                survey = _load_survey_object(survey_path)
                agent_list = _load_agent_list_object(agent_list_path) if agent_list_path else None
                scenario_list = (
                    _load_scenario_list_object(scenario_list_path)
                    if scenario_list_path
                    else None
                )

            result = Coop().create_human_survey(
                survey=survey,
                scenario_list=scenario_list,
                scenario_list_method=scenario_method,
                human_survey_name=human_survey_name,
                survey_description=survey_description,
                survey_alias=survey_alias,
                survey_visibility=survey_visibility,
                scenario_list_description=scenario_list_description,
                scenario_list_alias=scenario_list_alias,
                scenario_list_visibility=scenario_list_visibility,
                agent_list=agent_list,
                agent_list_description=agent_list_description,
                agent_list_alias=agent_list_alias,
                agent_list_visibility=agent_list_visibility,
                humanize_schema=humanize_schema_data,
                delivery_map=delivery_map_data,
            )
            data = jsonable(result)
            output(data, _asset_substitution_warnings(data))
        except SystemExit:
            raise
        except Exception as e:
            error(
                "HUMANIZE_ERROR",
                str(e),
                suggestion="Check the input objects, schema, aliases, visibility values, and Expected Parrot API key.",
                exit_code=EXIT_REMOTE,
            )


    def _build_humanize_schema_from_controls(
        *,
        survey,
        base_schema,
        optional_questions,
        required_questions,
        format_specs,
        slider_specs,
        comment_specs,
        exact_answer_specs,
        interview_mode_specs,
        interview_role_specs,
        voice_language_specs,
        text_language_specs,
        interviewer_name_specs,
        end_message_specs,
        end_policy_specs,
        complete_message_specs,
        checklist_item_specs,
        hidden_checklist_questions,
        visible_checklist_questions,
        custom_css_path,
        javascript_specs=(),
        clear_javascript_questions=(),
        logo_asset=None,
        logo_alt=None,
        logo_decorative=False,
        logo_position=None,
        clear_logo=False,
        back_button=False,
        no_back_past_questions=(),
        append_css_paths=(),
        inline_questions=(),
    ) -> dict:
        schema = json.loads(json.dumps(base_schema or {}))
        questions = schema.get("questions", {})
        if base_schema is None and survey is not None and not questions and not _has_humanize_schema_controls(
            optional_questions,
            required_questions,
            format_specs,
            slider_specs,
            comment_specs,
            exact_answer_specs,
            interview_mode_specs,
            interview_role_specs,
            voice_language_specs,
            text_language_specs,
            interviewer_name_specs,
            end_message_specs,
            end_policy_specs,
            complete_message_specs,
            checklist_item_specs,
            hidden_checklist_questions,
            visible_checklist_questions,
            custom_css_path or append_css_paths or inline_questions,
            javascript_specs,
            clear_javascript_questions,
            logo_asset,
            logo_alt,
            logo_decorative,
            logo_position,
            clear_logo,
            back_button,
            no_back_past_questions,
        ):
            for question_name in getattr(survey, "question_names", []):
                questions[question_name] = {}

        for question_name in _expand_question_names(optional_questions, survey):
            _question_entry(questions, question_name)["optional"] = True
        for question_name in _expand_question_names(required_questions, survey):
            entry = _question_entry(questions, question_name)
            entry["optional"] = False
            # Only valid on an optional question
            entry.pop("request_response", None)

        rating_formats: dict[str, str] = {}
        for question_name, format_type in _parse_key_value_specs(format_specs, "--format"):
            rating_formats.pop(question_name, None)
            if format_type not in {"radio", "dropdown", "stars", "input", "thermometer", "gauge"}:
                _humanize_usage_error(
                    "--format values must be radio, dropdown, stars, input, thermometer, or gauge."
                )
            entry = _question_entry(questions, question_name)
            new_format = {"type": format_type}
            if format_type in {"thermometer", "gauge"}:
                # These share the slider's bounds, so changing the look keeps them.
                previous = entry.get("format") or {}
                new_format.update(
                    {key: previous[key] for key in ("min", "max", "step") if key in previous}
                )
                rating_formats[question_name] = format_type
            entry["format"] = new_format

        for question_name, min_value, max_value, step in _parse_slider_specs(slider_specs):
            _question_entry(questions, question_name)["format"] = {
                "type": rating_formats.get(question_name, "slider"),
                "min": min_value,
                "max": max_value,
                "step": step,
            }

        for question_name, label in _parse_key_value_specs(comment_specs, "--comment"):
            _question_entry(questions, question_name)["comment"] = {"label": label}

        for question_name, answer in _parse_key_value_specs(exact_answer_specs, "--select-exact-answer"):
            _question_entry(questions, question_name)["custom_validation"] = {
                "select_exact_answer": answer
            }

        for question_name, mode in _parse_key_value_specs(interview_mode_specs, "--interview-mode"):
            if mode not in {"text", "voice", "both"}:
                _humanize_usage_error("--interview-mode values must be text, voice, or both.")
            _question_entry(questions, question_name)["interview_mode"] = mode

        for question_name, role in _parse_key_value_specs(interview_role_specs, "--interview-role"):
            if role not in ("interviewer", "interviewee"):
                _humanize_usage_error("--interview-role values must be interviewer or interviewee.")
            _question_entry(questions, question_name)["interview_role"] = role

        for question_name, language in _parse_key_value_specs(voice_language_specs, "--voice-language"):
            entry = _question_entry(questions, question_name)
            _schema_section(entry, "voice_interview_config")["language"] = language

        for question_name, language in _parse_key_value_specs(text_language_specs, "--text-language"):
            entry = _question_entry(questions, question_name)
            entry.setdefault("text_interview_config", {})["language"] = language

        for question_name, interviewer_name in _parse_key_value_specs(interviewer_name_specs, "--interviewer-name"):
            entry = _question_entry(questions, question_name)
            _schema_section(entry, "text_interview_config")["interviewer_name"] = interviewer_name

        for question_name, message in _parse_key_value_specs(end_message_specs, "--end-interview-message"):
            entry = _question_entry(questions, question_name)
            _schema_section(entry, "text_interview_config")["end_interview_message"] = message

        for question_name, control in _parse_key_value_specs(end_policy_specs, "--end-policy"):
            if control not in {"respondent", "interviewer_gated"}:
                _humanize_usage_error("--end-policy values must be respondent or interviewer_gated.")
            entry = _question_entry(questions, question_name)
            _schema_section(entry, "text_interview_config")["end_policy"] = {"control": control}

        for question_name, message in _parse_key_value_specs(complete_message_specs, "--interview-complete-message"):
            entry = _question_entry(questions, question_name)
            end_policy = _schema_section(entry, "text_interview_config", "end_policy")
            end_policy["control"] = "interviewer_gated"
            end_policy["interview_marked_complete_message"] = {
                "message": message,
                "method": "replace",
            }

        for question_name, item_id, label, instructions in _parse_checklist_item_specs(checklist_item_specs):
            entry = _question_entry(questions, question_name)
            checklist = _schema_section(entry, "text_interview_config", "checklist")
            checklist.setdefault("initial", {"type": "manual", "items": []})
            checklist["initial"].setdefault("type", "manual")
            checklist["initial"].setdefault("items", []).append(
                {
                    "id": item_id,
                    "label": label,
                    "instructions": instructions,
                }
            )

        for question_name in _expand_question_names(hidden_checklist_questions, survey):
            entry = _question_entry(questions, question_name)
            checklist = _schema_section(entry, "text_interview_config", "checklist")
            checklist.setdefault("initial", {"type": "manual", "items": []})
            checklist["participant_visibility"] = "hidden"
        for question_name in _expand_question_names(visible_checklist_questions, survey):
            entry = _question_entry(questions, question_name)
            checklist = _schema_section(entry, "text_interview_config", "checklist")
            checklist.setdefault("initial", {"type": "manual", "items": []})
            checklist["participant_visibility"] = "visible"

        if custom_css_path:
            _schema_section(schema, "survey")["custom_css"] = Path(custom_css_path).read_text(encoding="utf-8")
        if append_css_paths:
            settings = _schema_section(schema, "survey")
            parts = [settings["custom_css"]] if settings.get("custom_css") else []
            parts.extend(Path(path).read_text(encoding="utf-8-sig") for path in append_css_paths)
            settings["custom_css"] = "\n".join(parts)

        for name in dict.fromkeys(inline_questions):
            if survey is None or name not in survey.question_names:
                _humanize_usage_error(f"--inline-options needs a named question in --survey. Unknown question: {name!r}.")
            if survey[name].question_type not in {"linear_scale", "multiple_choice"}:
                _humanize_usage_error(f"--inline-options supports linear_scale and multiple_choice. {name!r} is {survey[name].question_type}.")
            entry = questions.get(name, {})
            if (entry.get("format") or {}).get("type", "radio") != "radio":
                _humanize_usage_error(f"--inline-options requires radio options for {name!r}.")
            selector = f'.edsl-survey-item[data-question-name={json.dumps(name, ensure_ascii=False)}] .edsl-options'
            rules = (
                f"{selector} {{ display: flex; flex-flow: row wrap; align-items: center; gap: 0.5rem; }}\n"
                f"{selector} > .edsl-option {{ margin-block: 0; max-width: 100%; overflow-wrap: anywhere; }}"
            )
            settings = _schema_section(schema, "survey")
            css = settings.get("custom_css") or ""
            if rules not in css:
                settings["custom_css"] = f"{css}\n{rules}" if css else rules

        scripted = set()
        for question_name, hook, script_path in _parse_javascript_specs(javascript_specs):
            # The hook is named even though "question.ready" is the only one today, so
            # the flag does not change shape when a second one exists. Whether it is a
            # known hook is left to schema validation, which has the list.
            entry = _question_entry(questions, question_name)
            if not isinstance(entry.get("javascript"), dict):
                entry["javascript"] = {}
            entry["javascript"].setdefault("hooks", {})[hook] = _read_javascript_file(
                script_path
            )
            scripted.add(question_name)
        for question_name in clear_javascript_questions:
            if question_name in scripted:
                _humanize_usage_error(
                    f"--javascript and --clear-javascript both name {question_name!r}."
                )
            _question_entry(questions, question_name)["javascript"] = None

        _apply_logo_controls(
            schema,
            logo_asset=logo_asset,
            logo_alt=logo_alt,
            logo_decorative=logo_decorative,
            logo_position=logo_position,
            clear_logo=clear_logo,
        )
        if back_button:
            _schema_section(schema, "survey", "navigation")[
                "back_button"
            ] = True
        for question_name in _expand_question_names(no_back_past_questions, survey):
            _schema_section(questions, question_name, "navigation")[
                "allow_back_past"
            ] = False

        if questions or base_schema is None:
            schema["questions"] = questions
        return schema


    def _has_humanize_schema_controls(*values) -> bool:
        return any(bool(value) for value in values)


    def _schema_section(mapping: dict, *keys: str) -> dict:
        """Open a section being edited; an optional section may be explicitly null."""
        for key in keys:
            if mapping.get(key) is None:
                mapping[key] = {}
            mapping = mapping[key]
        return mapping


    def _question_entry(questions: dict, question_name: str) -> dict:
        return questions.setdefault(question_name, {})


    def _expand_question_names(question_names, survey) -> list[str]:
        expanded = []
        for question_name in question_names:
            if question_name == "all":
                if survey is None:
                    _humanize_usage_error("'all' requires --survey.")
                expanded.extend(list(getattr(survey, "question_names", [])))
            else:
                expanded.append(question_name)
        return expanded


    def _parse_key_value_specs(specs, flag_name: str) -> list[tuple[str, str]]:
        parsed = []
        for spec in specs:
            if "=" not in spec:
                _humanize_usage_error(f"{flag_name} must be formatted as QUESTION=VALUE.")
            key, value = spec.split("=", 1)
            key = key.strip()
            value = value.strip()
            if not key or not value:
                _humanize_usage_error(f"{flag_name} must include both QUESTION and VALUE.")
            parsed.append((key, value))
        return parsed


    def _parse_slider_specs(specs) -> list[tuple[str, float, float, float]]:
        parsed = []
        for spec in specs:
            parts = spec.split(":", 3)
            if len(parts) != 4:
                _humanize_usage_error("--slider must be formatted as QUESTION:MIN:MAX:STEP.")
            question_name, min_value, max_value, step = parts
            try:
                parsed.append((question_name, float(min_value), float(max_value), float(step)))
            except ValueError:
                _humanize_usage_error("--slider MIN, MAX, and STEP must be numbers.")
        return parsed


    def _parse_checklist_item_specs(specs) -> list[tuple[str, str, str, str]]:
        parsed = []
        for spec in specs:
            parts = spec.split(":", 3)
            if len(parts) != 4:
                _humanize_usage_error(
                    "--checklist-item must be formatted as QUESTION:ID:LABEL:INSTRUCTIONS."
                )
            if not all(part.strip() for part in parts):
                _humanize_usage_error("--checklist-item values cannot be blank.")
            parsed.append(tuple(part.strip() for part in parts))
        return parsed


    def _write_json_schema(schema: dict, output_path: str) -> dict:
        path = Path(output_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        compressed = path.name.endswith(".json.gz")
        with private_output(path) as temporary:
            if compressed:
                with gzip.open(temporary, "wt", encoding="utf-8") as stream:
                    json.dump(schema, stream, indent=2, default=str)
            else:
                temporary.write_text(json.dumps(schema, indent=2, default=str), encoding="utf-8")
        return {"path": str(path), "format": "json.gz" if compressed else "json", "object_type": "HumanizeSchema"}


    def _load_jobs_object(path: str):
        from edsl.jobs import Jobs

        obj = _load_costable_object(Path(path))
        if not isinstance(obj, Jobs):
            error(
                "UNSUPPORTED_OBJECT",
                f"Expected a Jobs object, got {type(obj).__name__}.",
                exit_code=EXIT_VALIDATION,
            )
        return obj


    def _load_agent_list_object(path: str):
        from edsl.agents import AgentList

        obj = _load_costable_object(Path(path))
        if not isinstance(obj, AgentList):
            error(
                "UNSUPPORTED_OBJECT",
                f"Expected an AgentList object, got {type(obj).__name__}.",
                exit_code=EXIT_VALIDATION,
            )
        return obj


    def _load_scenario_list_object(path: str):
        from edsl.scenarios import ScenarioList

        obj = _load_costable_object(Path(path))
        if not isinstance(obj, ScenarioList):
            error(
                "UNSUPPORTED_OBJECT",
                f"Expected a ScenarioList object, got {type(obj).__name__}.",
                exit_code=EXIT_VALIDATION,
            )
        return obj


    def _read_routes_json(path: Optional[str]):
        if path is None:
            return None
        return _build_routes_input(path, None, None, None, None, None)


    def _build_routes_input(
        routes_path: Optional[str],
        owner_email_template: Optional[str],
        respondent_email_template: Optional[str],
        template_file: Optional[str],
        respondent_filter_path: Optional[str],
        subject: Optional[str],
        summary: bool = False,
    ):
        return build_routes_input_helper(
            routes_path,
            owner_email_template,
            respondent_email_template,
            template_file,
            respondent_filter_path,
            subject,
            read_json=_read_json_or_gzip,
            usage_error=_humanize_usage_error,
            summary=summary,
        )


    def _build_route_input(
        route_path: Optional[str],
        owner_email_template: Optional[str],
        respondent_email_template: Optional[str],
        template_file: Optional[str],
        respondent_filter_path: Optional[str],
        subject: Optional[str],
        required: bool = True,
        summary: bool = False,
    ):
        return build_route_input_helper(
            route_path,
            owner_email_template,
            respondent_email_template,
            template_file,
            respondent_filter_path,
            subject,
            read_json=_read_json_or_gzip,
            usage_error=_humanize_usage_error,
            required=required,
            summary=summary,
        )


    def _read_optional_text(path: Optional[str]) -> Optional[str]:
        return read_optional_text_helper(path)


    def _humanize_usage_error(message: str) -> None:
        error("USAGE_ERROR", message, exit_code=EXIT_USAGE)


    def _parse_javascript_specs(specs) -> list[tuple[str, str, str]]:
        parsed = []
        for key, path in _parse_key_value_specs(specs, "--javascript"):
            question_name, _, hook = key.partition(":")
            question_name, hook = question_name.strip(), hook.strip()
            if not question_name or not hook:
                _humanize_usage_error(
                    "--javascript must be formatted as QUESTION:HOOK=FILE, "
                    "e.g. rating:question.ready=rating.js."
                )
            parsed.append((question_name, hook, path))
        return parsed


    def _read_javascript_file(path: str) -> str:
        script = Path(path)
        if not script.is_file():
            _humanize_usage_error(f"--javascript file not found: {path}")
        source = script.read_text(encoding="utf-8")
        if not source.strip():
            _humanize_usage_error(f"--javascript file is empty: {path}")
        return source


    def _events_file_format(path: str) -> str:
        name = Path(path).name.lower()
        if name.endswith(".jsonl"):
            return "jsonl"
        if name.endswith(".json"):
            return "json"
        _humanize_usage_error("--output must end in .json or .jsonl.")


    def _stream_events_to_file(batches, path: str, file_format: str, key: str = "events"):
        """Write event batches to ``path`` as they arrive, each batch's rows under
        ``key``. Returns the number of rows written and the last batch, for its
        cursor.

        One batch is in memory at a time, however long the log. Through
        ``private_output``, so a download that fails part way leaves no file that
        looks complete, and payloads, which can be sensitive, are never readable by
        other users.
        """
        count = 0
        last_batch = None
        with private_output(path) as temp, temp.open("w", encoding="utf-8") as f:
            if file_format == "json":
                f.write("[")
            for batch in batches:
                last_batch = batch
                for event in batch[key]:
                    text = json.dumps(event, ensure_ascii=False, default=str)
                    if file_format == "jsonl":
                        f.write(text + "\n")
                    else:
                        f.write(("," if count else "") + "\n  " + text)
                    count += 1
            if file_format == "json":
                f.write("\n]\n" if count else "]\n")
        return count, last_batch


    def _check_asset_file(path: str) -> None:
        """Reject a file the server would reject, before it is uploaded."""
        from edsl.coop.coop_human_survey_assets import validate_asset_file
        from edsl.coop.exceptions import CoopValueError

        try:
            validate_asset_file(Path(path))
        except CoopValueError as e:
            error(
                "USAGE_ERROR",
                str(e),
                suggestion=_ASSET_FORMATS_SUGGESTION,
                exit_code=EXIT_USAGE,
            )


    def _report_retained_logo(exc: Exception, asset_uuid: str) -> None:
        """Fail a patch whose --logo-file upload was kept, naming the asset.

        The upload is not deleted: a patch that errored on the way back may still
        have been stored, and the survey would then be showing that logo.
        """
        suggestion = (
            f"The logo was added to your asset library as {asset_uuid}. Retry with "
            f"--logo-asset {asset_uuid}, or, if no survey uses it, remove it with "
            f"'ep humanize assets delete {asset_uuid}'."
        )
        asset_suggestion = _asset_error_suggestion(str(exc))
        if asset_suggestion:
            suggestion = f"{asset_suggestion} {suggestion}"
        error(
            "HUMANIZE_ERROR",
            str(exc),
            suggestion=suggestion,
            exit_code=EXIT_REMOTE,
        )


    def _asset_error_suggestion(message: str) -> str:
        """A suggestion for an unusable asset uuid, or an empty string.

        The server says "not found" both for an asset that does not exist and
        for one the caller may not use, so the suggestion covers the common
        case: a schema shared without the image it names.
        """
        if _ASSET_NOT_FOUND_PATTERN.search(message):
            return _ASSET_NOT_FOUND_SUGGESTION
        return ""


    def _asset_substitution_warnings(result) -> list:
        """Say so when the schema you sent is not the one now stored.

        Naming an asset you do not own copies it into your library under a new
        uuid, which a key in the response would not make obvious.
        """
        substitutions = (result or {}).get("asset_substitutions") or {}
        if not substitutions:
            return []
        moved = ", ".join(f"{old} -> {new}" for old, new in sorted(substitutions.items()))
        return [
            "Assets named by the schema were copied into your library under new "
            f"uuids, so the schema you sent is now out of date: {moved}"
        ]


    def _validate_logo_flags(
        *,
        allow_logo_file: bool,
        logo_asset,
        logo_file,
        logo_alt,
        logo_decorative,
        logo_position,
        clear_logo,
    ) -> None:
        """Check the logo flags against each other before any work is done."""
        if clear_logo and any(
            [logo_asset, logo_file, logo_alt is not None, logo_decorative, logo_position]
        ):
            _humanize_usage_error(
                "--clear-logo removes the logo, so it cannot be combined with the "
                "other logo flags."
            )
        if logo_asset and logo_file:
            _humanize_usage_error(
                "Provide either --logo-asset or --logo-file, not both."
            )
        if logo_file and not allow_logo_file:
            error(
                "USAGE_ERROR",
                "schema create cannot upload a file, because it makes no server "
                "calls.",
                suggestion=(
                    "Upload the image first with 'ep humanize assets upload "
                    "PATH', then pass its uuid as --logo-asset."
                ),
                exit_code=EXIT_USAGE,
            )
        if logo_decorative and logo_alt is not None:
            _humanize_usage_error(
                "Provide either --logo-alt or --logo-decorative, not both."
            )


    def _apply_logo_controls(
        schema: dict,
        *,
        logo_asset,
        logo_alt,
        logo_decorative,
        logo_position,
        clear_logo,
    ) -> None:
        """Write the logo flags into the schema's survey.branding.

        Clearing the logo writes an explicit null.
        """
        if clear_logo:
            _schema_section(schema, "survey")["branding"] = {"logo": None}
            return
        if not any(
            [logo_asset, logo_alt is not None, logo_decorative, logo_position]
        ):
            return

        survey = _schema_section(schema, "survey")
        branding = survey.get("branding") or {}
        logo = branding.get("logo") or {}

        if logo_asset:
            logo["source"] = {"type": "asset", "asset_uuid": logo_asset}
        if logo_decorative:
            logo["alt"] = ""
        elif logo_alt is not None:
            logo["alt"] = logo_alt
        if logo_position:
            logo["position"] = logo_position

        if "source" in logo and "alt" not in logo:
            _humanize_usage_error(
                "A logo needs alt text. Add --logo-alt TEXT, or --logo-decorative "
                "if the logo carries no information a respondent would miss."
            )

        branding["logo"] = logo
        survey["branding"] = branding


    def _apply_asset_substitutions(schema: dict, substitutions: dict) -> dict:
        """Rewrite asset uuids the server replaced with copies in your library."""
        if not substitutions:
            return schema

        def rewrite(node):
            if isinstance(node, dict):
                if node.get("type") == "asset" and node.get("asset_uuid") in substitutions:
                    return {**node, "asset_uuid": substitutions[node["asset_uuid"]]}
                return {key: rewrite(value) for key, value in node.items()}
            if isinstance(node, list):
                return [rewrite(item) for item in node]
            return node

        return rewrite(schema)


    def _schema_for_local_validation(schema: dict) -> dict:
        """A copy of the patch that is safe to validate as a whole schema.

        A logo with no source — what --logo-position alone produces — is a
        fragment the server merges into the stored logo. Validating it here
        would reject it for the source and alt that the stored logo already
        supplies, so it is left out of the copy.

        Likewise, request_response without optional relies on the stored question
        being optional. The copy assumes it is; the server checks the merged result.
        """
        partial = json.loads(json.dumps(schema))
        branding = (partial.get("survey") or {}).get("branding") or {}
        logo = branding.get("logo") or {}
        if logo and "source" not in logo:
            partial["survey"].pop("branding", None)
        for entry in (partial.get("questions") or {}).values():
            if isinstance(entry, dict) and entry.get("request_response"):
                entry.setdefault("optional", True)
        return partial


    def _save_edsl_object(obj, output_path: str) -> dict:
        path = Path(output_path)
        object_type = type(obj).__name__
        if path.suffix == ".ep":
            if not hasattr(obj, "git"):
                error(
                    "UNSUPPORTED_OBJECT",
                    f"{object_type} cannot be saved as a .ep package.",
                    exit_code=EXIT_VALIDATION,
                )
            info = obj.git.save(path)
            return {
                "path": info.get("path", str(path)),
                "format": "ep",
                "object_type": object_type,
                "commit": info.get("commit"),
                "branch": info.get("branch"),
            }
        if path.name.endswith(".json.gz"):
            with gzip.open(path, "wt", encoding="utf-8") as f:
                json.dump(obj.to_dict(), f, indent=2, default=str)
            return {"path": str(path), "format": "json.gz", "object_type": object_type}
        if path.suffix == ".json":
            path.write_text(json.dumps(obj.to_dict(), indent=2, default=str), encoding="utf-8")
            return {"path": str(path), "format": "json", "object_type": object_type}
        error(
            "USAGE_ERROR",
            f"Unsupported output extension: {path}",
            suggestion="Use .ep, .json, or .json.gz.",
            exit_code=EXIT_USAGE,
        )


    def _wait_for_humanize_delivery(
        coop,
        human_survey_uuid: str,
        delivery_uuid: str,
        poll_interval: float,
        timeout: Optional[float],
    ) -> dict:
        return jsonable(wait_for_delivery_helper(
            coop,
            human_survey_uuid,
            delivery_uuid,
            poll_interval,
            timeout,
        ))
