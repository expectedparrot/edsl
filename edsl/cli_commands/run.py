"""Run command for the EDSL CLI."""

from __future__ import annotations

import json
import sys
from contextlib import redirect_stdout
from io import StringIO
from typing import Optional

import click

from edsl.cli_commands.jobs import (
    _wait_for_remote_job, apply_file_tree, checked_assignment_summary, file_tree_option,
)
from edsl.cli_shared import (
    EXIT_ERROR,
    EXIT_USAGE,
    EXIT_VALIDATION,
    error,
    jsonable,
    load_any_object,
    load_list_input,
    output,
    raw_output_written,
    save_results,
)


def register(app: click.Group) -> None:
    # ---------------------------------------------------------------------------
    # ep run
    # ---------------------------------------------------------------------------

    @app.command("run")
    @click.option("--jobs", default=None, help="Path to a saved Jobs .ep or JSON file.")
    @click.option("--survey", default=None, help="Path to a saved Survey .ep or JSON file.")
    @click.option("--json", "--json_data", "json_data", default=None, help="Inline JSON.")
    @click.option("--question", "-q", default=None, help="Question text.")
    @click.option("--agents", "--agent-list", "--agent_list", "--personas", "--persona-list", "--persona_list",
                  "agent_list", help="Use a saved AgentList (.ep or JSON) or a CSV with one respondent per row. CSV columns become traits.")
    @file_tree_option
    @click.option("--scenarios", "--scenario-list", "--scenario_list", "scenario_list", help="Use a saved ScenarioList (.ep or JSON) or a CSV with one scenario per row.")
    @click.option("--models", "--model-list", "--model_list", "model_list", help="Run with every entry in a saved ModelList (.ep or JSON), including its saved settings.")
    @click.option("--model", "-m", default=None, help="Construct one model by name. Use --models FILE for a saved panel.")
    @click.option("--service", default=None, help="Inference service for --model.")
    @click.option("--base-url", default=None, help="Base URL for an OpenAI-compatible --model endpoint.")
    @click.option("--api-key-env", default=None, help="Environment variable containing the endpoint API key.")
    @click.option("--type", "-t", "qtype", default="free_text", help="Question type.")
    @click.option("--options", default=None, help="JSON array of question options, e.g. '[1,2,3,4,5]' for linear_scale.")
    @click.option("--name", default=None, help="Question name.")
    @click.option("--progress/--no_progress", default=False, help="Show progress bar on stderr.")
    @click.option("--background", is_flag=True, default=False, help="Submit remote job and return immediately.")
    @click.option("--wait", is_flag=True, default=False, help="Poll a --background job. Foreground runs already wait for results.")
    @click.option("--poll_interval", default=10.0, type=float, help="Seconds between status checks with --wait.")
    @click.option("--timeout", default=None, type=float, help="Maximum seconds to wait with --wait.")
    @click.option("--task-timeout", default=None, type=click.IntRange(min=1), help="Maximum seconds for each remotely executed interview.")
    @click.option("--remote_inference_description", default=None, help="Description for the remote job.")
    @click.option("--remote_inference_results_visibility", default="private", type=click.Choice(["private", "public", "unlisted"]), help="Visibility for remote results.")
    @click.option("--results_description", default=None, help="Display name for the remote Results object. Defaults to 'Untitled results'.")
    @click.option("--fresh", is_flag=True, default=False, help="Ignore cache.")
    @click.option("--n", "-n", "iterations", default=1, type=int, show_default=True, help="Number of iterations per question/scenario/agent/model combination.")
    @click.option("--expect-interviews", type=click.IntRange(min=0),
                  help="Require this many planned interviews per iteration after component overrides, before inference.")
    @click.option("--local", is_flag=True, default=False, help="Run EDSL on this machine. Hosted models still call their providers.")
    @click.option("--allow-partial", is_flag=True, default=False, help="Save and return usable partial remote results.")
    @click.option("--max-concurrency", default=None, type=click.IntRange(min=1), help="Maximum concurrent local interviews.")
    @click.option("--api-timeout", default=None, type=click.FloatRange(min=0.001), help="Local model API timeout in seconds.")
    @click.option("--save", default=None, help="Save Results JSON to file.")
    @click.option("--output", "-o", "output_path", default=None, help="Save Results to a file or .ep package.")
    @click.argument("input_path", required=False, type=click.Path(exists=True))
    def run(jobs, survey, json_data, question, agent_list, scenario_list, file_tree,
            model_list, model, service, base_url, api_key_env, qtype, options, name, progress, background,
            wait, poll_interval, timeout, task_timeout, remote_inference_description,
            remote_inference_results_visibility, results_description, fresh,
            iterations, expect_interviews, local, allow_partial, max_concurrency, api_timeout, save, output_path, input_path):
        """Run question(s) and get results.

        Use --models FILE to replace the saved job's panel for this run. A
        panel of test models runs offline with --local and uses each model's
        saved replies. To supply one new reply map across all assignments,
        use ep jobs test-case JOB.ep --all --responses replies.json.

        \b
        Examples:
          ep run --question "Review {{ scenario.file_tree }}" --file-tree paper.ep --model MODEL_ID --results_description "Paper review" -o review.ep
          ep run --question "What is 2+2?" --model gpt-4o --output results.ep
          ep run --question "Pick one." --type multiple_choice --options '["A","B"]' --name choice --output results.ep
          ep run --question "Rate your interest in {{ scenario.item }}." --type linear_scale --options '[1,2,3,4,5]' --name interest --agents people.csv --scenarios items.csv --models readers.ep --local -o ratings.ep
          ep run study.ep --models readers.ep --expect-interviews 12 --local --output rehearsal.ep
          ep run --jobs jobs.ep --local --output results.ep
          ep run --jobs jobs.ep --background
          ep run --jobs jobs.ep --background --wait --timeout 600 --output results.ep
          ep run --jobs jobs.ep --task-timeout 900 --output results.ep
          cat jobs.json | ep run --output results.json
        """
        from edsl.agents import AgentList as AgentListClass
        from edsl.scenarios import ScenarioList as ScenarioListClass
        from edsl.language_models import Model as ModelClass
        from edsl.language_models.model_list import ModelList as ModelListClass

        # Check mutually exclusive model flags
        if model and model_list:
            error("USAGE_ERROR", "--model and --models (--model_list) are mutually exclusive.",
                   exit_code=EXIT_USAGE)
        if (service or base_url or api_key_env) and not model:
            error("USAGE_ERROR", "--service, --base-url, and --api-key-env require --model.", exit_code=EXIT_USAGE)
        if wait and not background:
            error("USAGE_ERROR", "--wait requires --background.",
                   suggestion="Omit --wait and use --output FILE to save results when the run finishes. For a background job, use --background --wait.",
                   exit_code=EXIT_USAGE)
        if poll_interval <= 0:
            error("USAGE_ERROR", "--poll_interval must be greater than 0.",
                   exit_code=EXIT_USAGE)
        if timeout is not None and timeout <= 0:
            error("USAGE_ERROR", "--timeout must be greater than 0.",
                   exit_code=EXIT_USAGE)
        if iterations <= 0:
            error("USAGE_ERROR", "--n must be greater than 0.",
                   exit_code=EXIT_USAGE)

        # Step 1: Determine base input source
        sources = []
        if input_path:
            sources.append("path")
        if jobs:
            sources.append("jobs")
        if survey:
            sources.append("survey")
        if json_data:
            sources.append("json")
        if question:
            sources.append("question")

        stdin_data = _read_stdin() if not sources else None
        if stdin_data:
            sources.append("stdin")

        if len(sources) > 1:
            error("USAGE_ERROR",
                   f"Multiple input sources provided: {', '.join(sources)}. Only one allowed.",
                   suggestion="Use exactly one of: INPUT_PATH, --jobs, --survey, --json_data, --question, or stdin.",
                   exit_code=EXIT_USAGE)

        input_mode = sources[0] if sources else None
        if not input_mode:
            error("USAGE_ERROR", "No input provided.",
                   suggestion="Use INPUT_PATH, --jobs, --survey, --json_data, --question, or pipe JSON via stdin.",
                   exit_code=EXIT_USAGE)

        # Step 2: Build the Jobs object
        try:
            job = _build_job(
                input_mode=input_mode,
                input_path=input_path, jobs_path=jobs, survey_path=survey, json_str=json_data,
                stdin_data=stdin_data, question_text=question,
                question_type=qtype, question_options=options, question_name=name,
            )
        except SystemExit:
            raise
        except Exception as e:
            error("RUN_ERROR", f"Failed to build job: {e}",
                   suggestion="Use 'ep validate' to check your input.",
                   exit_code=EXIT_ERROR)

        # Step 3: Replace components on the loaded job so its schedule,
        # dependencies, filters, and assignment metadata survive the override.
        try:
            if agent_list:
                agents_obj = load_list_input(agent_list, AgentListClass, require_csv_rows=True)
                if not isinstance(agents_obj, AgentListClass):
                    raise TypeError(
                        f"--agent_list requires AgentList, got {type(agents_obj).__name__}"
                    )
                job.agents = agents_obj
            if file_tree:
                apply_file_tree(job, file_tree, scenario_list)
            elif scenario_list:
                scenarios_obj = load_list_input(scenario_list, ScenarioListClass, require_csv_rows=True)
                if not isinstance(scenarios_obj, ScenarioListClass):
                    raise TypeError(
                        "--scenario_list requires ScenarioList, "
                        f"got {type(scenarios_obj).__name__}"
                    )
                job.scenarios = scenarios_obj
            if model_list:
                models_obj = load_any_object(
                    model_list, expected_object_type="ModelList"
                )
                if not isinstance(models_obj, ModelListClass):
                    raise TypeError(
                        f"--model_list requires ModelList, got {type(models_obj).__name__}"
                    )
                job.models = models_obj
            if model:
                connection_kwargs = {}
                if base_url:
                    connection_kwargs["base_url"] = base_url
                if api_key_env:
                    connection_kwargs["api_key_env"] = api_key_env
                job.models = [ModelClass(model, service_name=service, **connection_kwargs)]
        except SystemExit:
            raise
        except Exception as e:
            error("RUN_ERROR", f"Failed to apply overrides: {e}", exit_code=EXIT_ERROR)

        # Step 4: Execute
        if save and output_path:
            error("USAGE_ERROR", "--save and --output are mutually exclusive.",
                   exit_code=EXIT_USAGE)

        if not background and not (save or output_path):
            error(
                "USAGE_ERROR",
                "Completed run results must be written to a file.",
                suggestion="Use '--output results.ep' or '--output results.json'. Use '--background' to submit a remote job and return metadata without waiting for results.",
                exit_code=EXIT_USAGE,
            )

        if background and not wait and (save or output_path):
            error("USAGE_ERROR", "Background jobs cannot be saved before completion.",
                   suggestion="Use 'ep jobs results <job_uuid> --output results.ep' after the job completes.",
                   exit_code=EXIT_USAGE)

        from .jobs import scenario_field_warnings

        if expect_interviews is not None:
            try:
                checked_assignment_summary(job, expect_interviews)
            except Exception as exc:
                error("VALIDATION_ERROR", f"Cannot determine the planned interview count: {exc}",
                      exit_code=EXIT_VALIDATION)
        envelope_warnings = scenario_field_warnings(job)
        from edsl.config import CONFIG
        from edsl.jobs.run_notices import (
            failed_answers_message,
            notify_failed_answers,
            silence_failed_answers,
        )

        original_api_timeout = CONFIG.EDSL_API_TIMEOUT
        try:
            if api_timeout is not None:
                CONFIG.EDSL_API_TIMEOUT = str(api_timeout)
            try:
                stdout_buffer = StringIO()
                with redirect_stdout(stdout_buffer), silence_failed_answers():
                    results_obj = job.run(
                        progress_bar=progress,
                        background=background,
                        remote_inference_description=remote_inference_description,
                        remote_inference_results_visibility=remote_inference_results_visibility,
                        results_description=results_description,
                        task_timeout=task_timeout,
                        fresh=fresh,
                        n=iterations,
                        disable_remote_inference=local,
                        verbose=False,
                        max_concurrency=max_concurrency,
                    )
                captured_stdout = stdout_buffer.getvalue().strip()
                if captured_stdout:
                    envelope_warnings.append(
                        {
                            "code": "SUPPRESSED_STDOUT",
                            "message": "Output emitted during job execution was captured to keep stdout as a single JSON envelope.",
                            "output": captured_stdout,
                        }
                    )
            except Exception as e:
                error("RUN_ERROR", f"Job execution failed: {e}", exit_code=EXIT_ERROR)
        finally:
            CONFIG.EDSL_API_TIMEOUT = original_api_timeout

        saved = None
        result_count = 0 if background else _safe_len(results_obj)
        remote_status = None
        if not background and not local:
            try:
                remote_status = _remote_status_from_results(results_obj)
            except Exception as e:
                recovery_details = {"status_error": str(e)}
                if save or output_path:
                    try:
                        saved = save_results(results_obj, output_path or save)
                        recovery_details["saved"] = saved
                    except Exception as save_error:
                        recovery_details["save_error"] = str(save_error)
                error(
                    "REMOTE_STATUS_UNAVAILABLE",
                    "Remote inference finished, but its authoritative status could not be verified.",
                    suggestion="Check the remote job status before using the saved Results.",
                    details=[recovery_details],
                    exit_code=EXIT_ERROR,
                )
            if remote_status is not None:
                status = str(remote_status.get("status") or "").lower()
                counts = _remote_interview_counts(remote_status, result_count)
                if status in {"failed", "cancelled", "canceled"} or (
                    status in {"partial_failed", "partially_failed"}
                    and (counts["completed_interviews"] == 0 or not allow_partial)
                ):
                    error(
                        "REMOTE_JOB_PARTIAL_FAILED"
                        if status in {"partial_failed", "partially_failed"}
                        else "REMOTE_JOB_FAILED",
                        "Remote inference produced no successful interviews."
                        if counts["completed_interviews"] == 0
                        else "Remote inference did not complete successfully.",
                        suggestion=(
                            "Retrieve the exception report with "
                            f"ep jobs errors {remote_status.get('job_uuid')} --output error.md."
                        ),
                        details=[_remote_failure_details(remote_status, counts)],
                        exit_code=EXIT_ERROR,
                    )
                if status in {"partial_failed", "partially_failed"}:
                    envelope_warnings.append(
                        {
                            "code": "REMOTE_PARTIAL_RESULTS",
                            "message": (
                                f"Remote inference completed {counts['completed_interviews']} "
                                f"of {counts['total_interviews']} interviews."
                            ),
                        }
                    )

        # Save if requested
        if (save or output_path) and not background:
            try:
                saved = save_results(results_obj, output_path or save)
                if raw_output_written(saved):
                    # Raw Results fill stdout, so there is no envelope to warn in.
                    notify_failed_answers(results_obj)
                    return
            except SystemExit:
                raise
            except Exception as e:
                error("RUN_ERROR", f"Failed to save results: {e}", exit_code=EXIT_ERROR)

        meta = {
            "input_mode": input_mode,
            "model_count": len(job.models) if hasattr(job, 'models') else 0,
            "agent_count": len(job.agents) if hasattr(job, 'agents') else 0,
            "scenario_count": len(job.scenarios) if hasattr(job, 'scenarios') else 0,
            "result_count": result_count,
            "n": iterations,
            "local": local,
        }
        if background:
            meta["remote_job"] = _remote_job_meta_from_results(results_obj)
            if wait:
                wait_data = _wait_for_remote_job(
                    meta["remote_job"].get("job_uuid"),
                    poll_interval=poll_interval,
                    timeout=timeout,
                    output_path=output_path or save,
                )
                meta["remote_job"]["wait"] = wait_data
                if "result_count" in wait_data:
                    meta["result_count"] = wait_data["result_count"]
                if wait_data.get("saved") is not None:
                    meta["saved"] = wait_data["saved"]
                    if raw_output_written(wait_data["saved"]):
                        return
        if saved is not None:
            meta["saved"] = saved
        if remote_status is not None:
            meta["remote_job"] = jsonable(remote_status)

        if not background:
            completion = (
                results_obj.completion_summary()
                if hasattr(results_obj, "completion_summary")
                else None
            )
            if completion is not None:
                meta["completion"] = completion
            task_history = getattr(results_obj, "task_history", None)
            failed_count = len(getattr(task_history, "unfixed_exceptions", []) or [])
            if completion is not None:
                failed_count = max(failed_count, completion["unsuccessful_interviews"])
                if completion["truncated_responses"]:
                    envelope_warnings.append(
                        {
                            "code": "TRUNCATED_RESPONSES",
                            "message": f"{completion['truncated_responses']} responses reached a provider token limit; parsed answers remain available.",
                        }
                    )
            if remote_status is not None and str(
                remote_status.get("status") or ""
            ).lower() in {"partial_failed", "partially_failed"}:
                counts = _remote_interview_counts(remote_status, result_count)
                failed_count = counts["failed_interviews"]
                result_count = counts["total_interviews"]
                meta["result_count"] = result_count
            meta["run_status"] = "partial" if failed_count else "complete"
            meta["failed_interview_count"] = failed_count
            meta["completed_interview_count"] = max(result_count - failed_count, 0)
            if failed_count:
                message = f"{failed_count}/{result_count} interviews failed."
                if completion is not None:
                    message = (
                        f"Found answers in {completion['answered_interviews']}/{completion['row_count']} "
                        f"result rows. {message}"
                    )
                warning = {"code": "PARTIAL_RESULTS", "message": message}
                try:
                    details = failed_answers_message(
                        results_obj, getattr(results_obj, "job_uuid", None)
                    )
                except Exception:
                    details = None
                if details:
                    warning["details"] = details.splitlines()
                if local and job.models and all(getattr(m, "model", None) == "test" for m in job.models):
                    warning["suggestion"] = (
                        "For a local regression check, use ep jobs test-case JOB.ep "
                        "--responses replies.json --expect answers.json. Supply a separate reply for each question."
                    )
                envelope_warnings.append(warning)

        output({"results": [], "meta": meta}, warnings=envelope_warnings)


    def _remote_job_meta_from_results(results_obj) -> dict:
        job_info = getattr(results_obj, "job_info", None)
        if job_info is None:
            return {"background": True}

        creation_data = getattr(job_info, "creation_data", None)
        logger = getattr(job_info, "logger", None)
        jobs_info = getattr(logger, "jobs_info", None)
        meta = {
            "background": True,
            "job_uuid": getattr(job_info, "job_uuid", None),
            "creation_data": jsonable(creation_data) if creation_data is not None else None,
            "new_format": getattr(job_info, "new_format", None),
        }
        for field in (
            "progress_bar_url",
            "remote_inference_url",
            "remote_cache_url",
            "results_uuid",
            "results_url",
            "error_report_url",
        ):
            value = getattr(jobs_info, field, None) if jobs_info is not None else None
            if value is not None:
                meta[field] = value
        meta["commands"] = {
            "status": f"ep jobs status {meta['job_uuid']}" if meta.get("job_uuid") else None,
            "results": f"ep jobs results {meta['job_uuid']} --output results.ep" if meta.get("job_uuid") else None,
            "errors": f"ep jobs errors {meta['job_uuid']} --output error.md" if meta.get("job_uuid") else None,
        }
        return meta


    def _safe_len(obj) -> Optional[int]:
        try:
            return len(obj)
        except Exception:
            return None


    def _remote_status_from_results(results_obj) -> Optional[dict]:
        results_uuid = getattr(results_obj, "results_uuid", None)
        job_uuid = getattr(results_obj, "job_uuid", None) or getattr(
            results_obj, "_job_uuid", None
        )
        if not (results_uuid or job_uuid):
            return None
        from edsl.coop import Coop

        lookup = {"results_uuid": results_uuid} if results_uuid else {"job_uuid": job_uuid}
        return dict(Coop().remote_inference_get(**lookup))


    def _remote_interview_counts(status_data: dict, fallback_total: int) -> dict:
        details = status_data.get("latest_job_run_details", {}) or {}
        interview_details = details.get("interview_details", {}) or {}
        total = interview_details.get("total_interviews")
        completed = interview_details.get("completed_interviews")
        with_exceptions = interview_details.get("interviews_with_exceptions") or 0
        total = fallback_total if total is None else total
        completed = 0 if completed is None else completed
        successful = max(completed - with_exceptions, 0)
        return {
            "total_interviews": total,
            "completed_interviews": successful,
            "failed_interviews": max(total - successful, 0),
        }


    def _remote_failure_details(status_data: dict, counts: dict) -> dict:
        latest = status_data.get("latest_job_run_details", {}) or {}
        return {
            "job_uuid": status_data.get("job_uuid"),
            "results_uuid": status_data.get("results_uuid"),
            **counts,
            "cost_usd": latest.get("cost_usd"),
            "error_report_uuid": latest.get("error_report_uuid"),
            "error_report_url": latest.get("error_report_url"),
            "remote_status": status_data.get("status"),
        }


    def _build_job(input_mode, input_path, jobs_path, survey_path, json_str, stdin_data,
                   question_text, question_type, question_options, question_name):
        """Build a Jobs object from the determined input source."""
        from edsl.jobs import Jobs
        from edsl.surveys import Survey as SurveyClass
        from edsl.questions.register_questions_meta import RegisterQuestionsMeta


        if input_mode == "path":
            return _load_jobs_from_path(input_path)

        if input_mode == "jobs":
            return _load_jobs_from_path(jobs_path)

        if input_mode == "survey":
            sv = load_any_object(survey_path, expected_object_type="Survey")
            if not isinstance(sv, SurveyClass):
                raise TypeError(
                    f"--survey requires Survey, got {type(sv).__name__}"
                )
            return Jobs(survey=sv)

        if input_mode in ("json", "stdin"):
            raw_str = json_str if input_mode == "json" else stdin_data
            try:
                data = json.loads(raw_str)
            except json.JSONDecodeError as e:
                error("INVALID_JSON", f"Failed to parse JSON: {e}", exit_code=EXIT_USAGE)
            return _build_job_from_json(data)

        if input_mode == "question":
            qname = question_name or "q0"
            type_map = RegisterQuestionsMeta.question_types_to_classes()
            if question_type not in type_map:
                error("UNKNOWN_QUESTION_TYPE", f"Unknown type: '{question_type}'",
                       suggestion=f"Available: {', '.join(sorted(type_map.keys()))}",
                       exit_code=EXIT_USAGE)
            kwargs = {"question_name": qname, "question_text": question_text}
            if question_options:
                try:
                    kwargs["question_options"] = json.loads(question_options)
                except json.JSONDecodeError:
                    error("INVALID_JSON", "Failed to parse --options as JSON array.",
                           exit_code=EXIT_USAGE)
            cls = type_map[question_type]
            q = cls(**kwargs)
            sv = SurveyClass(questions=[q])
            return Jobs(survey=sv)

        error("USAGE_ERROR", f"Unknown input mode: {input_mode}", exit_code=EXIT_USAGE)


    def _load_jobs_from_path(path: str):
        from edsl.jobs import Jobs

        job = load_any_object(path, expected_object_type="Jobs")
        if not isinstance(job, Jobs):
            raise TypeError(f"Jobs input requires Jobs, got {type(job).__name__}")
        return job


    def _build_job_from_json(data: dict):
        """Build a Jobs from parsed JSON, auto-detecting shape."""
        from edsl.jobs import Jobs
        from edsl.surveys import Survey as SurveyClass
        from edsl.agents import Agent
        from edsl.scenarios import Scenario
        from edsl.language_models import Model as ModelClass
        from edsl.questions.register_questions_meta import RegisterQuestionsMeta

        # Shape 1: serialized Jobs (has "survey" key)
        if "survey" in data and isinstance(data["survey"], dict):
            return Jobs.from_dict(data)

        # Shape 2: lightweight job spec (has "questions" array)
        if "questions" in data and isinstance(data["questions"], list):
            type_map = RegisterQuestionsMeta.question_types_to_classes()
            questions = []
            for i, qd in enumerate(data["questions"]):
                qtype = qd.pop("type", qd.pop("question_type", "free_text"))
                if "question_name" not in qd:
                    qd["question_name"] = f"q{i}"
                if qtype not in type_map:
                    error("UNKNOWN_QUESTION_TYPE", f"Unknown type in questions[{i}]: '{qtype}'",
                           exit_code=EXIT_VALIDATION)
                questions.append(type_map[qtype](**qd))

            sv = SurveyClass(questions=questions)
            agents = [Agent(traits=a.get("traits", a)) for a in data.get("agents", [])]
            scenarios = [Scenario(s) for s in data.get("scenarios", [])]
            models_list = [ModelClass(m) if isinstance(m, str) else ModelClass(**m) for m in data.get("models", [])]

            return Jobs(
                survey=sv,
                agents=agents or None,
                models=models_list or None,
                scenarios=scenarios or None,
            )

        # Shape 3: single question shorthand
        if "type" in data and "question_text" in data:
            type_map = RegisterQuestionsMeta.question_types_to_classes()
            qtype = data.pop("type", data.pop("question_type", "free_text"))
            if "question_name" not in data:
                data["question_name"] = "q0"
            if qtype not in type_map:
                error("UNKNOWN_QUESTION_TYPE", f"Unknown type: '{qtype}'",
                       exit_code=EXIT_VALIDATION)
            q = type_map[qtype](**{k: v for k, v in data.items() if k != "question_type"})
            sv = SurveyClass(questions=[q])
            return Jobs(survey=sv)

        error("VALIDATION_ERROR",
               "Could not determine JSON shape. Expected serialized Jobs, lightweight job spec, or single question.",
               suggestion="Use 'ep schema survey' to see accepted shapes.",
               exit_code=EXIT_VALIDATION)


    def _read_stdin() -> Optional[str]:
        if sys.stdin.isatty():
            return None
        return sys.stdin.read()
