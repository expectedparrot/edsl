"""Remote job commands for the EDSL CLI."""

from __future__ import annotations

import json
import shlex
import time
from pathlib import Path
from .job_receipts import audit_receipts, same_receipt

import click

from edsl.cli_shared import (
    EXIT_ERROR,
    EXIT_NOT_FOUND,
    EXIT_REMOTE,
    EXIT_USAGE,
    EXIT_VALIDATION,
    error,
    jsonable,
    load_any_object,
    load_git_object,
    load_openable_json,
    output,
    raw_output_written,
    save_edsl_object,
    save_new_edsl_object,
    save_results,
)


JOB_COMPONENTS = {
    "survey": "survey",
    "agent_list": "agents",
    "scenario_list": "scenarios",
    "model_list": "models",
}


file_tree_option = click.option(
    "--file-tree", type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="Use one local FileTree .ep snapshot as {{ scenario.file_tree }} in place of --scenarios. "
         "The job includes all files in the snapshot.",
)


def apply_file_tree(job, path, scenarios_path):
    """Bind the committed snapshot, without repository history or a Coop sync."""
    from edsl.file_trees import FileTree
    from edsl.scenarios import Scenario, ScenarioList

    if scenarios_path:
        error("USAGE_ERROR", "Choose either --file-tree or --scenarios.", exit_code=EXIT_USAGE)
    tree = load_git_object(path, sync_coop=False)
    if not isinstance(tree, FileTree):
        error("UNSUPPORTED_OBJECT", f"Expected a FileTree, got {type(tree).__name__}.",
              suggestion="Use ep file-trees create to capture the files in a .ep package.",
              exit_code=EXIT_USAGE)
    if scenario_field_warnings(job, fields={"file_tree"}):
        error("UNREFERENCED_FILE_TREE", "No survey template references the file_tree field.",
              suggestion="Include {{ scenario.file_tree }} in the question that should receive the files.",
              exit_code=EXIT_VALIDATION)
    job.scenarios = ScenarioList([Scenario({"file_tree": tree})])


def checked_assignment_summary(job, expected, *, matching=None):
    plan = job.assignment_summary()
    if matching is not None:
        plan["matching"] = matching
    if expected is None:
        return plan
    # A filtered job normally defers evaluating its filter until execution.
    if plan["interviews_per_iteration"] is None:
        plan["interviews_per_iteration"] = len(job)
    planned = plan["interviews_per_iteration"]
    if expected != planned:
        suggestion = "Check the assignment plan and the number of models."
        if plan["assignment_mode"] == "cross":
            suggestion = (
                "Each agent is paired with every scenario. For assigned rows, use ep jobs build "
                "with --match-agents-scenarios AGENT_FIELD SCENARIO_FIELD "
                "(e.g. respondent_id respondent_id). For rows already aligned by position, "
                "use --pair-agents-scenarios."
            )
        elif matching is not None:
            suggestion = "Each matched scenario is scheduled once per model. Check the scenario and model counts."
        error("INTERVIEW_COUNT_MISMATCH",
              f"Expected {expected} interviews per iteration, but this job plans {planned}.",
              suggestion=suggestion, details=[plan], exit_code=EXIT_VALIDATION)
    return plan


def scenario_field_warnings(job, *, fields=None):
    """Report scenario columns without a direct reference in authored survey templates."""
    if fields is None:
        fields = job.scenarios.parameters
    if not fields or not job.survey.questions:
        return []
    from jinja2 import TemplateError
    from edsl.workflows.visibility import template_references

    unused = set(fields)
    for item in job.survey.recombined_questions_and_instructions():
        if getattr(item, "question_type", None) == "functional":
            return []  # Python code can read arbitrary scenario keys.
        try:
            for path in template_references(item.to_dict(add_edsl_version=False)):
                if path[0] == "scenario":
                    # Whole-scenario, dynamic-key and mapping-method access may
                    # consume any field. Static analysis cannot rule fields out.
                    if (
                        len(path) == 1
                        or not isinstance(path[1], str)
                        or path[1] in vars(dict)
                    ):
                        return []
                    unused.discard(path[1])
                else:
                    unused.discard(path[0])
        except TemplateError:
            return []  # A diagnostic must not prevent saving a supported survey.
    if not unused:
        return []
    return [{
        "code": "UNREFERENCED_SCENARIO_FIELDS",
        "fields": sorted(unused),
        "message": (
            "These scenario fields have no direct reference in the survey's question "
            "or instruction templates. Keeping fields for routing or analysis can be "
            "intentional. Pipe any details respondents should see into the relevant "
            "question. For simulated respondent profiles, consider an AgentList. "
            "Check an assigned interview with ep jobs preview-prompt JOBS_FILE QUESTION_NAME."
        ),
    }]


def _verify_results_receipt(job_uuid, supplied, status):
    """Check a supplied receipt against the job record before returning or saving data."""
    issued = status.get("results_uuid")
    details = [
        {
            "job_uuid": job_uuid,
            "supplied_results_uuid": supplied,
            "published_results_uuid": issued,
            "status": status.get("status"),
        }
    ]
    if not issued:
        error(
            "RESULTS_NOT_AVAILABLE",
            f"Job {job_uuid} has no published Results receipt.",
            suggestion=f"Check its status with ep jobs status {shlex.quote(job_uuid)}.",
            details=details,
            exit_code=EXIT_NOT_FOUND,
        )
    if not same_receipt(issued, supplied):
        error(
            "RESULTS_RECEIPT_MISMATCH",
            f"Job {job_uuid} published Results {issued}. The supplied receipt is {supplied}.",
            suggestion="Check the job and Results IDs on the handoff before filing these answers.",
            details=details,
            exit_code=EXIT_VALIDATION,
        )


def register(jobs_group: click.Group) -> None:
    from .survey_take import take

    jobs_group.add_command(take)
    jobs_group.add_command(audit_receipts)
    from . import job_prompt_preview
    from .job_test_case import test_case
    from .job_assignment_comparison import compare_assignments
    from .job_variants import variants

    jobs_group.add_command(variants)
    jobs_group.add_command(compare_assignments)
    job_prompt_preview.register(jobs_group)
    jobs_group.add_command(test_case)
    from .paper import export_job_pdf, read_scans_command

    jobs_group.add_command(export_job_pdf)
    jobs_group.add_command(read_scans_command)

    @jobs_group.command("build")
    @click.option("--survey", "survey_path", required=True, type=click.Path(exists=True), help="Survey object package/file.")
    @click.option("--agents", "--personas", "agents_path", default=None, type=click.Path(exists=True), help="AgentList or PersonaList package/file.")
    @file_tree_option
    @click.option("--scenarios", "scenarios_path", default=None, type=click.Path(exists=True), help="ScenarioList object package/file.")
    @click.option("--models", "models_path", default=None, type=click.Path(exists=True), help="ModelList object package/file.")
    @click.option("--output", "-o", "output_path", required=True, help="Output Jobs .ep package or serialized file.")
    @click.option(
        "--pair-agents-scenarios", "--pair-personas-scenarios", is_flag=True,
        help="Pair agent and scenario rows by position. Supply equal lengths in matching order. Each pair uses every selected model.",
    )
    @click.option(
        "--match-agents-scenarios", "--match-personas-scenarios", nargs=2, multiple=True, metavar="AGENT_FIELD SCENARIO_FIELD",
        help="Match a scenario field to an agent trait or agent.name. Repeat for compound keys: all pairs must match the same agent. Each assigned scenario uses every model.",
    )
    @click.option(
        "--expect-interviews", type=click.IntRange(min=0),
        help="Require this many planned interviews per iteration before saving.",
    )
    def jobs_build(
        survey_path, agents_path, scenarios_path, file_tree, models_path, output_path,
        pair_agents_scenarios, match_agents_scenarios, expect_interviews,
    ):
        """Build a Jobs object from saved EDSL object packages/files.

        \b
        Examples:
          ep jobs build --survey survey.ep --output jobs.ep
          ep jobs build --survey review.ep --file-tree paper.ep --output jobs.ep
          ep jobs build --survey survey.ep --agents agents.ep --output jobs.ep
          ep jobs build --survey survey.ep --scenarios scenarios.ep --models models.ep --output jobs.ep
          ep jobs build --survey survey.ep --agents agents.ep --scenarios scenarios.ep --models models.ep --output jobs.ep
          ep jobs build --survey survey.ep --agents reviewers.ep --scenarios claims.ep --match-agents-scenarios desk_code assigned_desk --output jobs.ep
          ep jobs build --survey survey.json --agents agents.json --models models.json --output jobs.json

        \b
        Next:
          ep run --jobs jobs.ep --local --output results.ep
          ep run --jobs jobs.ep --background
          ep jobs preview-prompt jobs.ep QUESTION_NAME
          ep jobs cost jobs.ep
        """
        if pair_agents_scenarios and match_agents_scenarios:
            error("USAGE_ERROR", "Choose one assignment method: --pair-agents-scenarios or --match-agents-scenarios.", exit_code=EXIT_USAGE)
        try:
            from edsl.agents import AgentList
            from edsl.jobs import Jobs
            from edsl.language_models import ModelList
            from edsl.scenarios import ScenarioList
            from edsl.surveys import Survey

            survey = _load_typed_object(Path(survey_path), Survey, "Survey")
            job = Jobs(survey=survey)

            agents = None
            scenarios = None
            models = None
            if file_tree:
                apply_file_tree(job, file_tree, scenarios_path)
                scenarios = job.scenarios
            elif scenarios_path:
                scenarios = _load_typed_object(Path(scenarios_path), ScenarioList, "ScenarioList")
                if len(scenarios) > 0:
                    job = job.by(scenarios)
            if agents_path:
                agents = _load_typed_object(Path(agents_path), AgentList, "AgentList")
                if len(agents) > 0:
                    job = job.by(agents)
            if models_path:
                models = _load_typed_object(Path(models_path), ModelList, "ModelList")
                if len(models) > 0:
                    job = job.by(models)

            if pair_agents_scenarios:
                if not agents or not scenarios or len(agents) != len(scenarios):
                    error(
                        "VALIDATION_ERROR",
                        "Pairing requires nonempty --agents and --scenarios lists of equal length.",
                        suggestion="Align the two inputs in respondent order before pairing.",
                        exit_code=EXIT_VALIDATION,
                    )
                job.zip_assign()
            matching = None
            if match_agents_scenarios:
                from .job_matching import match_scenario_owners

                matching = match_scenario_owners(job, match_agents_scenarios)
            plan = checked_assignment_summary(job, expect_interviews, matching=matching)
            saved = save_edsl_object(job, output_path, object_type="Jobs")
            if raw_output_written(saved):
                return
            output(
                {
                    "object_type": "Jobs",
                    **plan,
                    "question_count": len(survey.questions),
                    "question_names": list(survey.question_names),
                    "agent_count": len(agents) if agents is not None else 0,
                    "scenario_count": len(scenarios) if scenarios is not None else 0,
                    "model_count": len(models) if models is not None else 0,
                    "saved": saved,
                },
                warnings=scenario_field_warnings(job),
            )
        except SystemExit:
            raise
        except Exception as e:
            error(
                "JOBS_BUILD_ERROR",
                str(e),
                suggestion="Check that inputs are the expected Survey, AgentList, ScenarioList, and ModelList objects.",
                exit_code=EXIT_USAGE,
            )

    local_file = click.Path(exists=True, dir_okay=False)

    @jobs_group.command("extract")
    @click.argument("path", type=local_file)
    @click.argument("component", type=click.Choice([*JOB_COMPONENTS.values(), "personas"]))
    @click.option("--output", "-o", "destination", required=True, type=click.Path(dir_okay=False),
                  help="New .ep, .json, or .json.gz file, or - for raw JSON.")
    @click.option("--ref", help="Read a specific revision of a local .ep job.")
    def extract_component(path, component, destination, ref):
        """Save the job's complete survey, roster, scenarios or model list for reuse."""
        from edsl import Jobs

        try:
            job = load_any_object(path, preview=True, ref=ref)
            if not isinstance(job, Jobs):
                error("UNSUPPORTED_OBJECT", f"Expected Jobs, got {type(job).__name__}.",
                      suggestion="Pass the saved Jobs file containing the component.", exit_code=EXIT_USAGE)
            if component == "personas":
                component = "agents"
            saved = save_new_edsl_object(getattr(job, component), destination)
            if not raw_output_written(saved):
                output({"source": path, "component": component, "saved": saved})
        except Exception as exc:
            error("JOBS_EXTRACT_ERROR", str(exc), exit_code=EXIT_ERROR)

    @jobs_group.command("edit")
    @click.argument("path", type=local_file)
    @click.option("--survey", type=local_file, help="Replace the survey from a local file.")
    @click.option("--agents", "--personas", type=local_file, help="Replace the entire respondent list.")
    @click.option("--scenarios", type=local_file, help="Replace the entire scenario list.")
    @click.option("--models", type=local_file, help="Replace the entire model list.")
    @click.option("--output", "-o", "destination", type=click.Path(dir_okay=False), help="Defaults to the input file.")
    @click.option("--cross-models", is_flag=True, help="Use each replacement model once per distinct assigned agent/scenario pair, in first-seen pair order.")
    def edit_job(path, survey, agents, scenarios, models, destination, cross_models):
        """Replace components of a saved job locally without running it."""
        from edsl import AgentList, Jobs, ModelList, ScenarioList, Survey

        components = (
            ("survey", survey, Survey), ("agents", agents, AgentList),
            ("scenarios", scenarios, ScenarioList), ("models", models, ModelList),
        )
        if cross_models and (not models or agents or scenarios):
            error("USAGE_ERROR", "--cross-models requires --models and the existing agents and scenarios.", exit_code=EXIT_USAGE)
        if not any(source for _, source, _ in components):
            error("USAGE_ERROR", "Supply at least one component to replace.", exit_code=EXIT_USAGE)
        try:
            job = load_any_object(path, preview=True)
            if not isinstance(job, Jobs):
                raise ValueError(f"Expected Jobs, got {type(job).__name__}.")
            changed = []
            for name, source, expected in components:
                if source is None:
                    continue
                component = load_any_object(source, preview=True)
                if not isinstance(component, expected):
                    raise ValueError(f"--{name} requires {expected.__name__}, got {type(component).__name__}.")
                if name == "models" and cross_models:
                    job.cross_models_with_assigned_pairs(component)
                elif (name == "models" and len(component) != len(job.models)
                      and job.assignment_summary()["assignment_mode"] in ("explicit", "zip")):
                    error(
                        "VALIDATION_ERROR", "Changing the panel size requires a new interview assignment.",
                        suggestion="Add --cross-models to use each model once per existing agent/scenario pair. For model-specific assignments, build a new assignment plan.",
                        exit_code=EXIT_VALIDATION,
                    )
                else:
                    setattr(job, name, component)
                changed.append(name)
            if job.treatment_assignment is not None:
                job.set_treatment_assignment(job.treatment_assignment)
            summary = job.assignment_summary()
            saved = save_edsl_object(job, destination or path, sync_coop=False)
            if not raw_output_written(saved):
                output(
                    {"object_type": "Jobs", "replaced": changed, "saved": saved, **summary},
                    warnings=scenario_field_warnings(job),
                )
        except Exception as exc:
            error("VALIDATION_ERROR", str(exc), exit_code=EXIT_VALIDATION)

    @jobs_group.command("set-treatment-assignment")
    @click.argument("jobs_path", type=click.Path(exists=True))
    @click.option(
        "--policy",
        "policy_value",
        default=None,
        help="Treatment-assignment JSON or a path to a JSON file.",
    )
    @click.option("--clear", is_flag=True, help="Remove the treatment assignment.")
    @click.option(
        "--output",
        "output_path",
        default=None,
        help="Output Jobs package/file; defaults to JOBS_PATH.",
    )
    def set_treatment_assignment(jobs_path, policy_value, clear, output_path):
        """Set an explicit treatment schedule on a Jobs package."""
        if clear == (policy_value is not None):
            error(
                "USAGE_ERROR",
                "Provide exactly one of --policy or --clear.",
                exit_code=EXIT_USAGE,
            )
        try:
            from edsl.jobs import Jobs

            job = _load_typed_object(Path(jobs_path), Jobs, "Jobs")
            if clear:
                job.set_treatment_assignment(None)
            else:
                job.set_treatment_assignment(_load_json_object_or_file(policy_value))
            saved = save_edsl_object(
                job, output_path or jobs_path, object_type="Jobs"
            )
            if raw_output_written(saved):
                return
            policy = job.treatment_assignment
            output(
                {
                    "object_type": "Jobs",
                    "treatment_assignment": (
                        None
                        if policy is None
                        else {
                            "design_id": policy.design_id,
                            "unit": policy.unit,
                            "conditions": policy.conditions,
                            "balance": policy.balance,
                            "schedule_counts": policy.condition_counts(),
                        }
                    ),
                    "saved": saved,
                }
            )
        except SystemExit:
            raise
        except Exception as e:
            error(
                "TREATMENT_ASSIGNMENT_ERROR",
                str(e),
                suggestion=(
                    "Check condition scenario indices, unit keys, schedule coverage, "
                    "and balance counts."
                ),
                exit_code=EXIT_VALIDATION,
            )

    @jobs_group.command("list")
    @click.option("--status", "statuses", multiple=True, help="Filter by status. Can be repeated.")
    @click.option("--query", "-q", default=None, help="Search by description.")
    @click.option("--page", default=1, type=int, help="Page number.")
    @click.option("--page_size", default=10, type=int, help="Results per page (max 100).")
    @click.option("--sort_ascending", is_flag=True, default=False, help="Sort oldest first.")
    def jobs_list(statuses, query, page, page_size, sort_ascending):
        """List remote jobs."""
        try:
            from edsl.coop import Coop

            status_filter = list(statuses) or None
            result = Coop().remote_inference_list(
                status=status_filter,
                search_query=query,
                page=page,
                page_size=page_size,
                sort_ascending=sort_ascending,
            )
            jobs_data = jsonable(list(result))
            data = {
                "jobs": jobs_data,
                "page": page,
                "page_size": page_size,
                "returned_count": len(jobs_data),
                "status": status_filter,
                "query": query,
                "sort_ascending": sort_ascending,
            }
            for attr in ("current_page", "total_pages", "total_count"):
                if hasattr(result, attr):
                    data[attr] = getattr(result, attr)
            output(data)
        except SystemExit:
            raise
        except Exception as e:
            error(
                "JOBS_ERROR",
                str(e),
                suggestion="Check your filters and Expected Parrot API key.",
                exit_code=EXIT_REMOTE,
            )

    @jobs_group.command("status", short_help="Check job status or verify a job and Results receipt.")
    @click.argument("job_uuid", required=False)
    @click.option("--results", "results_uuid", default=None, help="Look up a job by Results UUID. With JOB_UUID, verify the pair.")
    @click.option("--include_json", is_flag=True, default=False, help="Include serialized job JSON when available.")
    def jobs_status(job_uuid, results_uuid, include_json):
        """Get remote job status. Supply both IDs to verify that the job published that Results receipt."""
        if not job_uuid and not results_uuid:
            error("USAGE_ERROR", "Provide JOB_UUID or --results <uuid>.", exit_code=EXIT_USAGE)
        try:
            from edsl.coop import Coop

            result = Coop().new_remote_inference_get(
                job_uuid=job_uuid,
                results_uuid=None if job_uuid else results_uuid,
                include_json_string=include_json,
            )
            if job_uuid and results_uuid:
                _verify_results_receipt(job_uuid, results_uuid, result)
            data = jsonable(result)
            commands = _job_recovery_commands(job_uuid or result.get("job_uuid"), result)
            if commands:
                data["commands"] = commands
            output(data)
        except SystemExit:
            raise
        except Exception as e:
            error(
                "JOBS_ERROR",
                str(e),
                suggestion="Check the job/results UUID and Expected Parrot API key.",
                exit_code=EXIT_REMOTE,
            )

    @jobs_group.command("results", short_help="Fetch answers by ID or verify a job and receipt before saving.")
    @click.argument("job_uuid", required=False)
    @click.option("--results", "results_uuid", default=None, help="Fetch this receipt directly, or verify it against JOB_UUID before saving.")
    @click.option("--output", "-o", "output_path", default=None, help="Save Results to a JSON file or .ep package.")
    def jobs_results(job_uuid, results_uuid, output_path):
        """Fetch saved answers from a published Results object or the finished job runner.

        With JOB_UUID and --results together, verify the receipt before downloading
        or saving. A mismatched receipt returns RESULTS_RECEIPT_MISMATCH.
        """
        if not job_uuid and not results_uuid:
            error("USAGE_ERROR", "Provide JOB_UUID or --results <uuid>.", exit_code=EXIT_USAGE)
        try:
            from edsl.coop import Coop
            from edsl.jobs.remote_job_status import (
                recover_runner_results,
                runner_results_available,
            )

            coop = Coop()
            status = None
            if job_uuid:
                status = coop.new_remote_inference_get(job_uuid=job_uuid)
                if results_uuid:
                    _verify_results_receipt(job_uuid, results_uuid, status)
                results_uuid = status.get("results_uuid")
                if not results_uuid and not runner_results_available(status):
                    job_status = str(status.get("status") or "unknown").lower()
                    if job_status in {"failed", "partial_failed", "partially_failed"}:
                        suggestion = f"Read the error report with ep jobs errors {shlex.quote(job_uuid)} --output error.md."
                    else:
                        suggestion = f"Check the job with ep jobs status {shlex.quote(job_uuid)}."
                    error(
                        "RESULTS_NOT_AVAILABLE",
                        f"No Results object is available for job {job_uuid} (status: {job_status}).",
                        suggestion=suggestion,
                        exit_code=EXIT_NOT_FOUND,
                    )

            if results_uuid:
                results_obj = coop.pull(results_uuid, expected_object_type="results")
            else:
                results_obj, results_uuid = recover_runner_results(coop, job_uuid)
            data = {
                "result_source": "published" if results_uuid else "runner",
                "job_uuid": job_uuid,
                "results_uuid": results_uuid,
                "status": status.get("status") if status else None,
                "result_count": len(results_obj) if hasattr(results_obj, "__len__") else None,
            }
            if status is not None:
                data["cost_reconciliation"] = results_obj.reconcile_job_cost(status, notify=False)
            else:
                data["commands"] = {"status": shlex.join(["ep", "jobs", "status", "--results", results_uuid])}
            if output_path:
                data["saved"] = save_results(results_obj, output_path)
                if raw_output_written(data["saved"]):
                    return
            reconciliation = data.get("cost_reconciliation", {})
            warnings = [reconciliation["message"]] if reconciliation.get("status") == "mismatch" else []
            if str(data["status"]).lower() in {"partial_failed", "partially_failed"}:
                warnings.append({
                    "code": "REMOTE_PARTIAL_RESULTS",
                    "message": "Coopr reported a partially failed job. Check the error report before interpreting these rows.",
                })
                data["commands"] = {"errors": f"ep jobs errors {shlex.quote(job_uuid)} --output error.md"}
            output(data, warnings=warnings)
        except SystemExit:
            raise
        except Exception as e:
            error(
                "JOBS_ERROR",
                str(e),
                suggestion="Check the job/results UUID, output path, and Expected Parrot API key.",
                exit_code=EXIT_REMOTE,
            )

    @jobs_group.command("errors")
    @click.argument("job_uuid")
    @click.option("--format", "error_format", type=click.Choice(["markdown", "json"]), default="markdown", show_default=True, help="Rendered report, or the raw task history.")
    @click.option("--output", "-o", "output_path", default=None, help="Write the error report to this path.")
    def jobs_errors(job_uuid, error_format, output_path):
        """Fetch the latest remote job error report.

        \b
        Examples:
          ep jobs errors 0b8f4e12-1234-5678-9abc-def012345678
          ep jobs errors 0b8f4e12-1234-5678-9abc-def012345678 --output errors.md
          ep jobs errors 0b8f4e12-1234-5678-9abc-def012345678 --format json

        \b
        Notes:
          A task history can contain prompts, agent traits, scenarios, raw model
          responses and tracebacks, so treat --format json output as sensitive.
        """
        try:
            import json as json_mod

            from edsl.coop import Coop

            if error_format == "json":
                task_history = Coop().get_error_report_task_history(job_uuid)
                data = {**task_history, "saved_to": None}
                if task_history.get("has_task_history") is False:
                    data["commands"] = {"markdown": f"ep jobs errors {shlex.quote(job_uuid)}"}
                if output_path:
                    path = Path(output_path)
                    path.write_text(
                        json_mod.dumps(task_history, indent=2), encoding="utf-8"
                    )
                    data["saved_to"] = str(path)
                output(data)
                return

            report = Coop().get_error_report_markdown(job_uuid)
            data = {"job_uuid": job_uuid, "markdown": report, "saved_to": None}
            if output_path:
                path = Path(output_path)
                path.write_text(report, encoding="utf-8")
                data["saved_to"] = str(path)
            output(data)
        except SystemExit:
            raise
        except Exception as e:
            error(
                "JOBS_ERROR",
                str(e),
                suggestion="Check the job UUID and Expected Parrot API key.",
                exit_code=EXIT_REMOTE,
            )

    @jobs_group.command("manifest")
    @click.argument("job_uuid")
    @click.option("--page_size", default=100, type=int, help="Results page size for manifest calculation.")
    def jobs_manifest(job_uuid, page_size):
        """Fetch the paginated results manifest for a remote job."""
        try:
            from edsl.coop import Coop

            output(jsonable(Coop().remote_inference_results_manifest(job_uuid, page_size=page_size)))
        except SystemExit:
            raise
        except Exception as e:
            error(
                "JOBS_ERROR",
                str(e),
                suggestion="Check the job UUID, page size, and Expected Parrot API key.",
                exit_code=EXIT_REMOTE,
            )

    @jobs_group.command("page")
    @click.argument("job_uuid")
    @click.option("--page", "page_number", default=0, type=int, help="Zero-based results page number.")
    @click.option("--page_size", default=100, type=int, help="Results per page.")
    def jobs_page(job_uuid, page_number, page_size):
        """Fetch one raw paginated results page for a remote job."""
        try:
            from edsl.coop import Coop

            output(
                jsonable(
                    Coop().remote_inference_results_page(
                        job_uuid,
                        page=page_number,
                        page_size=page_size,
                    )
                )
            )
        except SystemExit:
            raise
        except Exception as e:
            error(
                "JOBS_ERROR",
                str(e),
                suggestion="Check the job UUID, page arguments, and Expected Parrot API key.",
                exit_code=EXIT_REMOTE,
            )

    @jobs_group.command("cancel")
    @click.argument("job_uuid")
    @click.option("--yes", is_flag=True, default=False, help="Confirm cancellation.")
    def jobs_cancel(job_uuid, yes):
        """Cancel a queued or running remote job."""
        if not yes:
            error(
                "CONFIRMATION_REQUIRED",
                "Cancelling a remote job requires --yes.",
                suggestion="Re-run with --yes if you intend to cancel this job.",
                exit_code=EXIT_USAGE,
            )
        try:
            from edsl.coop import Coop

            output(jsonable(Coop().cancel_remote_inference_job(job_uuid)))
        except SystemExit:
            raise
        except Exception as e:
            error(
                "JOBS_ERROR",
                str(e),
                suggestion="Check the job UUID and Expected Parrot API key.",
                exit_code=EXIT_REMOTE,
            )

    @jobs_group.command("wait")
    @click.argument("job_uuid")
    @click.option("--poll", "poll_interval", default=10.0, type=float, show_default=True, help="Seconds between status polls.")
    @click.option("--timeout", default=None, type=float, help="Maximum seconds to wait.")
    @click.option("--output", "-o", "output_path", default=None, help="Save completed Results to this path.")
    def jobs_wait(job_uuid, poll_interval, timeout, output_path):
        """Poll a remote job until it reaches a terminal status."""
        try:
            data = _wait_for_remote_job(job_uuid, poll_interval, timeout, output_path)
            if raw_output_written(data.get("saved")):
                return
            output(data)
        except SystemExit:
            raise
        except Exception as e:
            error(
                "JOBS_ERROR",
                str(e),
                suggestion="Check the job UUID, polling arguments, and Expected Parrot API key.",
                exit_code=EXIT_REMOTE,
            )

    @jobs_group.command("cost")
    @click.argument("object_path", type=click.Path(exists=True))
    @click.option("--iterations", default=1, type=int, help="Number of iterations.")
    @click.option("--model", default=None, help="Model name to use for this estimate.")
    def jobs_cost(object_path, iterations, model):
        """Estimate remote run cost for a local Jobs or Survey object."""
        try:
            from edsl.coop import Coop
            from edsl.jobs import Jobs
            from edsl.language_models import Model
            from edsl.surveys import Survey

            obj = _load_costable_object(Path(object_path))
            if not isinstance(obj, (Jobs, Survey)):
                error(
                    "UNSUPPORTED_OBJECT",
                    f"Cost estimation requires a Jobs or Survey object, got {type(obj).__name__}.",
                    exit_code=EXIT_VALIDATION,
                )
            if model:
                if isinstance(obj, Survey):
                    obj = Jobs(survey=obj, models=[Model(model)])
                else:
                    obj = Jobs(
                        survey=obj.survey,
                        agents=obj.agents,
                        models=[Model(model)],
                        scenarios=obj.scenarios,
                    )
            cost_data = Coop().remote_inference_cost(obj, iterations=iterations)
            from edsl.language_models.output_token_policy import (
                model_token_policy,
                token_limit_warnings,
            )

            cost_data["output_token_policies"] = [
                model_token_policy(m) for m in getattr(obj, "models", [])
            ]
            cost_warnings = [
                {"code": "COST_ESTIMATE_UNCERTAIN", "message": message}
                for message in [
                    *(cost_data.get("warnings") or []),
                    *token_limit_warnings(getattr(obj, "models", [])),
                ]
            ]
            output(jsonable(cost_data), warnings=cost_warnings)
        except SystemExit:
            raise
        except Exception as e:
            error(
                "JOBS_ERROR",
                str(e),
                suggestion="Check the object path, model, iterations, and Expected Parrot API key.",
                exit_code=EXIT_REMOTE,
            )


def _load_costable_object(path: Path):
    if path.is_dir() or path.suffix == ".ep":
        return load_git_object(path)
    return load_openable_json(path)


def _load_typed_object(path: Path, expected_type, type_name: str):
    obj = _load_costable_object(path)
    if not isinstance(obj, expected_type):
        error(
            "UNSUPPORTED_OBJECT",
            f"Expected {type_name}, got {type(obj).__name__}: {path}",
            exit_code=EXIT_USAGE,
        )
    return obj


def _load_json_object_or_file(value: str) -> dict:
    path = Path(value)
    try:
        is_file = path.is_file()
    except OSError:
        is_file = False
    raw = path.read_text(encoding="utf-8") if is_file else value
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        error(
            "INVALID_JSON",
            f"Failed to parse treatment policy JSON: {exc}",
            exit_code=EXIT_USAGE,
        )
    if not isinstance(data, dict):
        error("INVALID_JSON", "Treatment policy JSON must be an object.", exit_code=EXIT_USAGE)
    return data


def _job_recovery_commands(job_uuid, status, output_path=None):
    from edsl.jobs.remote_job_status import runner_results_available

    if not job_uuid:
        return {}
    if (
        str(status.get("status")).lower() == "completed"
        and not status.get("results_uuid")
        and runner_results_available(status)
    ):
        return {
            "results": shlex.join(
                [
                    "ep",
                    "jobs",
                    "results",
                    job_uuid,
                    "--output",
                    output_path or "results.ep",
                ]
            )
        }
    if str(status.get("status")).lower() not in {
        "failed",
        "partial_failed",
        "partially_failed",
    }:
        return {}
    commands = {"errors": f"ep jobs errors {shlex.quote(job_uuid)} --output error.md"}
    if status.get("results_uuid") or runner_results_available(status):
        commands["results"] = shlex.join(
            [
                "ep",
                "jobs",
                "results",
                job_uuid,
                "--output",
                output_path or "partial-results.ep",
            ]
        )
    return commands


def _wait_for_remote_job(
    job_uuid: str,
    poll_interval: float,
    timeout: float | None,
    output_path: str | None,
) -> dict:
    from edsl.coop import Coop
    from edsl.jobs.remote_job_status import (
        TERMINAL_STATUSES,
        recover_runner_results,
        runner_results_available,
    )

    if not job_uuid:
        error("RUN_ERROR", "Background job did not return a job UUID.", exit_code=EXIT_ERROR)

    coop = Coop()
    started_at = time.monotonic()
    polls = 0

    while True:
        status_data = coop.new_remote_inference_get(job_uuid=job_uuid)
        polls += 1
        last_status = status_data.get("status")
        normalized_status = str(last_status or "").lower()
        if normalized_status in TERMINAL_STATUSES:
            break
        if timeout is not None and time.monotonic() - started_at >= timeout:
            return {
                "completed": False,
                "timed_out": True,
                "polls": polls,
                "elapsed_seconds": round(time.monotonic() - started_at, 3),
                "last_status": last_status,
                "status": jsonable(status_data),
            }
        time.sleep(max(0, poll_interval))

    data = {
        "completed": normalized_status == "completed",
        "timed_out": False,
        "polls": polls,
        "elapsed_seconds": round(time.monotonic() - started_at, 3),
        "last_status": last_status,
        "status": jsonable(status_data),
    }

    results_uuid = status_data.get("results_uuid") if status_data else None
    if normalized_status == "completed" and results_uuid:
        results_obj = coop.pull(results_uuid, expected_object_type="results")
        data["results_uuid"] = results_uuid
        data["result_count"] = len(results_obj) if hasattr(results_obj, "__len__") else None
        if output_path:
            data["saved"] = save_results(results_obj, output_path)
            if raw_output_written(data["saved"]):
                return data
    elif (
        normalized_status == "completed" and output_path and runner_results_available(status_data)
    ):
        obj, receipt = recover_runner_results(coop, job_uuid)
        data.update(
            result_source="published" if receipt else "runner",
            results_uuid=receipt,
            result_count=len(obj),
            saved=save_results(obj, output_path),
        )
    elif commands := _job_recovery_commands(job_uuid, status_data, output_path):
        data["commands"] = commands
        if results_uuid:
            data["results_uuid"] = results_uuid

    return data
