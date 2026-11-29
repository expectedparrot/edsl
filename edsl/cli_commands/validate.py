"""Validation command for the EDSL CLI."""

from __future__ import annotations

import json
import sys
from typing import Optional

import click

from .matrix_rows import matrix_row_warnings

from edsl.cli_shared import (
    EXIT_NOT_FOUND,
    EXIT_USAGE,
    EXIT_VALIDATION,
    error,
    is_serialized_prompt,
    load_any_object,
    output,
    package_content_warning,
    read_serialized_object,
)


def register(app: click.Group) -> None:
    # ---------------------------------------------------------------------------
    # ep validate
    # ---------------------------------------------------------------------------

    @app.command()
    @click.option("--file", "file_path", default=None, help="Local .ep package or JSON file to validate. Checks tracked archive contents against the saved revision.")
    @click.option("--json", "--json_data", "json_data", default=None, help="Inline JSON string.")
    @click.option("--type", "force_type", default=None, help="Force validation as type.")
    @click.option("--allow-scenario-field", multiple=True,
                  help="For Evaluation, restrict compiled scenario context to these field names. Repeat for each permitted field.")
    def validate(file_path, json_data, force_type, allow_scenario_field):
        """Validate a question, survey, job, or judgment evaluation without executing."""
        raw = None
        loaded_type = None
        if file_path:
            from pathlib import Path

            path = Path(file_path)
            if path.is_dir() or path.suffix == ".ep":
                if not path.exists():
                    error("FILE_NOT_FOUND", f"Package does not exist: {path}", exit_code=EXIT_NOT_FOUND)
                try:
                    loaded = load_any_object(file_path, preview=True)
                    mismatch = package_content_warning(loaded, path)
                    if mismatch:
                        error(mismatch["code"], mismatch["message"], suggestion=mismatch["suggestion"],
                              details=[{"commit": mismatch["commit"], "changed_files": mismatch["changed_files"]}],
                              exit_code=EXIT_VALIDATION)
                    loaded_type = loaded.__class__.__name__
                    raw = loaded.to_dict()
                except Exception as exc:
                    error(
                        "INVALID_PACKAGE", f"Could not reopen {path}: {exc}",
                        suggestion=(
                            "Create the package with EDSL. For a ScenarioList, save the records as a JSON "
                            "array and run 'ep scenarios create --from-json rows.json -o repaired.ep'."
                            if force_type == "scenario_list" else
                            "Use the matching ep create command or the object's .git.save(path) method, then validate the saved package."
                        ), exit_code=EXIT_VALIDATION,
                    )
            else:
                raw = read_serialized_object(path)
        elif json_data:
            try:
                raw = json.loads(json_data)
            except json.JSONDecodeError as e:
                error("INVALID_JSON", f"Failed to parse JSON: {e}",
                       exit_code=EXIT_USAGE)
        else:
            stdin_data = read_stdin()
            if stdin_data:
                try:
                    raw = json.loads(stdin_data)
                except json.JSONDecodeError as e:
                    error("INVALID_JSON", f"Failed to parse JSON from stdin: {e}",
                           exit_code=EXIT_USAGE)

        if raw is None:
            error("USAGE_ERROR", "No input provided.",
                   suggestion="Use --file, --json_data, or pipe JSON via stdin.",
                   exit_code=EXIT_USAGE)

        warnings_list = []

        # Detect object type
        obj_type = force_type
        if not obj_type:
            class_name = loaded_type or raw.get("edsl_class_name")
            serialized_types = {
                "Survey": "survey",
                "Evaluation": "evaluation",
                "Jobs": "job",
                "AgentList": "agent_list",
                "ScenarioList": "scenario_list",
            }
            if class_name in serialized_types:
                obj_type = serialized_types[class_name]
            elif is_serialized_prompt(raw):
                obj_type = "prompt"
            elif "survey" in raw and isinstance(raw.get("survey"), dict):
                obj_type = "job"
            elif "questions" in raw and isinstance(raw.get("questions"), list):
                obj_type = "job_lightweight"
            elif ("type" in raw or "question_type" in raw) and "question_text" in raw:
                obj_type = "question"
            else:
                obj_type = "unknown"

        if allow_scenario_field and obj_type != "evaluation":
            error("USAGE_ERROR", "--allow-scenario-field applies to an Evaluation.",
                  suggestion="Validate a saved Evaluation with --type evaluation.", exit_code=EXIT_USAGE)
        try:
            if obj_type == "evaluation":
                from edsl.evaluations import Evaluation

                actual = loaded_type or raw.get("edsl_class_name")
                if actual is not None and actual != "Evaluation":
                    error("VALIDATION_ERROR", f"Expected Evaluation, found {actual}.",
                          suggestion="Bind the survey and scenarios to a JudgmentModel with survey.to_evaluation(), then save the Evaluation.",
                          exit_code=EXIT_VALIDATION)
                plan = Evaluation.from_dict(raw).compile()
                fields = sorted({key for batch in plan.batches for key in batch.state["scenario"]})
                outside = sorted(set(fields) - set(allow_scenario_field))
                if allow_scenario_field and outside:
                    error("EVALUATION_CONTEXT_MISMATCH", "Compiled requests include unexpected scenario fields.",
                          suggestion="Project the scenarios onto the permitted columns before binding them to the Evaluation.",
                          details=[{"unexpected_fields": outside}], exit_code=EXIT_VALIDATION)
                output({"valid": True, "object_type": "evaluation",
                        "result_count": len(plan.rows), "request_count": len(plan.batches),
                        "judgment_count": sum(len(batch.questions) for batch in plan.batches),
                        "question_names": plan.survey.question_names, "scenario_fields": fields})
            elif obj_type == "question":
                normalized = _validate_question(raw, warnings_list)
                output({"valid": True, "object_type": "question", "normalized": normalized}, warnings=warnings_list)
            elif obj_type == "job":
                from edsl.jobs import Jobs
                job = Jobs.from_dict(raw)
                warnings_list.extend(matrix_row_warnings(job.survey))
                output({"valid": True, "object_type": "job", "normalized": raw}, warnings=warnings_list)
            elif obj_type == "job_lightweight":
                _validate_lightweight_job(raw, warnings_list)
                output({"valid": True, "object_type": "job_lightweight", "normalized": raw}, warnings=warnings_list)
            elif obj_type == "survey":
                from edsl.surveys import Survey
                survey = Survey.from_dict(raw)
                warnings_list.extend(matrix_row_warnings(survey))
                output({"valid": True, "object_type": "survey", "normalized": raw}, warnings=warnings_list)
            elif obj_type == "agent_list":
                from edsl.agents import AgentList
                AgentList.from_dict(raw)
                output({"valid": True, "object_type": "agent_list", "normalized": raw}, warnings=warnings_list)
            elif obj_type == "scenario_list":
                from edsl.scenarios import ScenarioList
                ScenarioList.from_dict(raw)
                output({"valid": True, "object_type": "scenario_list", "normalized": raw}, warnings=warnings_list)
            elif obj_type == "prompt":
                output(_validate_prompt(raw, warnings_list), warnings=warnings_list)
            else:
                error("VALIDATION_ERROR", "Could not determine object type from input.",
                       suggestion="Use --type to specify: question, survey, job, evaluation, agent_list, scenario_list, prompt.",
                       exit_code=EXIT_VALIDATION)
        except SystemExit:
            raise
        except Exception as e:
            error("VALIDATION_ERROR", f"Input failed validation: {e}",
                   suggestion="Check the input against 'ep schema' output.",
                   exit_code=EXIT_VALIDATION)


    def _validate_prompt(raw: dict, warnings_list: list) -> dict:
        """Validate a prompt dict and report its template variables.

        Text that is not a valid Jinja template is still a valid prompt, so a
        template error is a warning rather than a failure.
        """
        from jinja2 import TemplateError

        from edsl.prompts import Prompt

        prompt = Prompt.from_dict(raw)
        try:
            template_variables = sorted(set(prompt.template_variables()))
        except TemplateError as e:
            template_variables = []
            warnings_list.append(f"Prompt text is not a valid Jinja template: {e}")
        return {
            "valid": True,
            "object_type": "prompt",
            "template_variables": template_variables,
            "normalized": prompt.to_dict(),
        }


    def _validate_question(raw: dict, warnings_list: list) -> dict:
        """Validate and normalize a single question dict."""
        from edsl.questions.register_questions_meta import RegisterQuestionsMeta


        qtype = raw.get("type", raw.get("question_type", "free_text"))
        type_map = RegisterQuestionsMeta.question_types_to_classes()

        if qtype not in type_map:
            error("VALIDATION_ERROR", f"Unknown question type: '{qtype}'",
                   suggestion=f"Available: {', '.join(sorted(type_map.keys()))}",
                   exit_code=EXIT_VALIDATION)

        if "question_name" not in raw:
            raw["question_name"] = "q0"
            warnings_list.append({
                "code": "AUTO_GENERATED_NAME",
                "message": "question_name was omitted and set to 'q0'",
            })

        kwargs = {k: v for k, v in raw.items() if k not in (
            "type", "question_type", "edsl_class_name", "edsl_version"
        )}

        cls = type_map[qtype]
        q = cls(**kwargs)
        normalized = {"type": qtype, **{k: v for k, v in raw.items() if k != "type" and k != "question_type"}}
        return normalized


    def _validate_lightweight_job(raw: dict, warnings_list: list) -> None:
        """Validate a lightweight job spec."""
        questions = raw.get("questions", [])
        if not questions:
            error("VALIDATION_ERROR", "Job spec has empty 'questions' array.",
                   exit_code=EXIT_VALIDATION)

        for i, q in enumerate(questions):
            if "question_text" not in q:
                error("VALIDATION_ERROR",
                       f"questions[{i}] missing 'question_text'.",
                       exit_code=EXIT_VALIDATION)
            if "question_name" not in q:
                q["question_name"] = f"q{i}"
                warnings_list.append({
                    "code": "AUTO_GENERATED_NAME",
                    "message": f"questions[{i}].question_name was omitted and set to 'q{i}'",
                })






    def read_stdin() -> Optional[str]:
        if sys.stdin.isatty():
            return None
        return sys.stdin.read()
