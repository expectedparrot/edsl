"""Validation command for the EDSL CLI."""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path
from typing import Optional

import click

from .matrix_rows import matrix_row_warnings

from edsl.cli_shared import (
    cli_object_type,
    EXIT_NOT_FOUND,
    EXIT_ERROR,
    EXIT_USAGE,
    EXIT_VALIDATION,
    error,
    is_serialized_prompt,
    load_any_object,
    load_survey_docx,
    output,
    package_content_warning,
    private_output,
    read_serialized_object,
)
from .option_order import review_option_order


def _warning_csv_cell(value):
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, str) and (
        value.lstrip().startswith(("=", "+", "-", "@")) or value.startswith(("\t", "\r", "\n"))
    ):
        return "'" + value
    return value


def _write_warnings_csv(path, warnings, selected_columns):
    rows = [warning if isinstance(warning, dict) else {"message": warning} for warning in warnings]
    columns = dict.fromkeys(["code", "message"])
    for row in rows:
        columns.update(dict.fromkeys(row))
    if selected_columns and rows:
        unknown = [key for key in selected_columns if key not in columns]
        if unknown:
            error("USAGE_ERROR", f"Unknown warning column(s): {', '.join(unknown)}.",
                  f"Available columns: {', '.join(columns)}.", exit_code=EXIT_USAGE)
    fields = list(dict.fromkeys(selected_columns)) if selected_columns else list(columns)
    with private_output(path) as temporary, temporary.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow([_warning_csv_cell(key) for key in fields])
        for row in rows:
            writer.writerow([_warning_csv_cell(row.get(key)) for key in fields])


def register(app: click.Group) -> None:
    # ---------------------------------------------------------------------------
    # ep validate
    # ---------------------------------------------------------------------------

    @app.command()
    @click.option("--file", "file_path", default=None, help="Local .ep package, JSON file, or EDSL programming .docx to validate. Checks tracked archive contents against the saved revision.")
    @click.option("--json", "--json_data", "json_data", default=None, help="Inline JSON string.")
    @click.option("--type", "force_type", type=cli_object_type, metavar="TEXT", default=None, help="Force validation as type, e.g. persona_list.")
    @click.option("--warnings-csv", type=click.Path(dir_okay=False, path_type=Path), help="Save one CSV row per warning, including a header when there are none.")
    @click.option("--warning-column", multiple=True, help="Write only these warning fields to --warnings-csv. Repeat in desired order.")
    @click.option("--warning-code", multiple=True, help="Limit the exported CSV to these structured warning codes. Repeat to include more than one.")
    @click.option("--allow-scenario-field", multiple=True,
                  help="For Evaluation, restrict compiled scenario context to these field names. Repeat for each permitted field.")
    def validate(file_path, json_data, force_type, allow_scenario_field, warnings_csv, warning_column, warning_code):
        """Validate a question, survey, job, Results, or evaluation without executing."""
        if warning_code and not warnings_csv:
            error("USAGE_ERROR", "--warning-code requires --warnings-csv.", exit_code=EXIT_USAGE)
        if warning_column and not warnings_csv:
            error("USAGE_ERROR", "--warning-column requires --warnings-csv.", exit_code=EXIT_USAGE)
        raw = None
        loaded_type = None
        if file_path:
            path = Path(file_path)
            if path.suffix.lower() == ".docx" and not path.is_dir():
                loaded = load_survey_docx(path)
                loaded_type = "Survey"
                raw = loaded.to_dict()
            elif path.is_dir() or path.suffix == ".ep":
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
                    # A reopened FileTree has already verified every path and blob.
                    # Avoid creating a second base64 copy of potentially large assets.
                    raw = {"edsl_class_name": "FileTree"} if loaded_type == "FileTree" else loaded.to_dict()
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

        if not isinstance(raw, dict):
            error("VALIDATION_ERROR", "Expected a serialized EDSL object (a JSON object).",
                  exit_code=EXIT_VALIDATION)

        warnings_list = []

        def report(data):
            if warnings_csv is not None:
                source = Path(file_path).resolve() if file_path and file_path != "-" else None
                if source and (source in warnings_csv.resolve().parents or
                               (warnings_csv.exists() and source.samefile(warnings_csv))):
                    error("USAGE_ERROR", "Choose a warnings report separate from the input.", exit_code=EXIT_USAGE)
                try:
                    rows = [w for w in warnings_list if isinstance(w, dict) and w.get("code") in warning_code] if warning_code else warnings_list
                    _write_warnings_csv(warnings_csv, rows, warning_column)
                except OSError as exc:
                    error("WRITE_ERROR", f"Could not save warnings report: {exc}", exit_code=EXIT_ERROR)
                data["warnings_report"] = {"path": str(warnings_csv), "count": len(rows)}
            output(data, warnings=warnings_list)


        # Detect object type
        obj_type = force_type
        if not obj_type:
            class_name = loaded_type or raw.get("edsl_class_name")
            serialized_types = {
                "Survey": "survey",
                "Evaluation": "evaluation",
                "ResearchAgentSession": "research_agent_session",
                "FileTree": "file_tree",
                "Jobs": "job",
                "Agent": "agent",
                "Results": "results",
                "AgentList": "agent_list",
                "ScenarioList": "scenario_list",
            }
            if class_name in serialized_types:
                obj_type = serialized_types[class_name]
            elif is_serialized_prompt(raw):
                obj_type = "prompt"
            elif "survey" in raw and "data" in raw:
                obj_type = "results"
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
            if obj_type == "research_agent_session":
                from edsl import ResearchAgentSession
                session = loaded if loaded_type == "ResearchAgentSession" else ResearchAgentSession.from_dict(raw)
                report({"valid": True, "object_type": obj_type, "message_count": len(session.messages), "file_count": len(session.files)})
            elif obj_type == "file_tree":
                from edsl.file_trees import FileTree

                if raw.get("edsl_class_name", "FileTree") != "FileTree":
                    raise ValueError("Expected a FileTree")
                tree = loaded if loaded_type == "FileTree" else FileTree.from_dict(raw)
                report({"valid": True, "object_type": "file_tree", "file_count": len(tree)})
            elif obj_type == "evaluation":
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
                report({"valid": True, "object_type": "question", "normalized": normalized})
            elif obj_type == "results":
                from edsl.results import Results

                actual = loaded_type or raw.get("edsl_class_name")
                if actual is not None and actual != "Results":
                    raise ValueError(f"Expected Results, found {actual}.")
                if not isinstance(raw.get("data"), list):
                    raise ValueError("Results.data must be a list of result records.")
                results = Results.from_dict(raw)
                report({"valid": True, "object_type": "results",
                        "validation_scope": "deserialization",
                        "result_count": len(results),
                        "question_names": results.survey.question_names})
            elif obj_type == "job":
                from edsl.jobs import Jobs
                from .routing_labels import review_routing_labels

                job = Jobs.from_dict(raw)
                warnings_list.extend(matrix_row_warnings(job.survey))
                scope, findings = review_routing_labels(job.survey, source=file_path)
                warnings_list.extend(findings)
                option_scope, option_findings = review_option_order(job.survey)
                warnings_list.extend(option_findings)
                report({"valid": True, "object_type": "job", "routing_label_check": scope, "option_order_check": option_scope, "normalized": raw})
            elif obj_type == "job_lightweight":
                _validate_lightweight_job(raw, warnings_list)
                report({"valid": True, "object_type": "job_lightweight", "normalized": raw})
            elif obj_type == "survey":
                from edsl.surveys import Survey
                from .routing_labels import review_routing_labels

                survey = Survey.from_dict(raw)
                warnings_list.extend(matrix_row_warnings(survey))
                scope, findings = review_routing_labels(survey, source=file_path)
                warnings_list.extend(findings)
                option_scope, option_findings = review_option_order(survey)
                warnings_list.extend(option_findings)
                report({"valid": True, "object_type": "survey", "routing_label_check": scope, "option_order_check": option_scope, "normalized": raw})
            elif obj_type == "agent":
                from edsl.agents import Agent
                if raw.get("edsl_class_name", "Agent") != "Agent" or not isinstance(raw.get("traits"), dict):
                    raise ValueError("Expected a serialized Agent with a traits dictionary.")
                Agent.from_dict(raw)
                report({"valid": True, "object_type": "agent", "normalized": raw})
            elif obj_type == "agent_list":
                from edsl.agents import AgentList
                AgentList.from_dict(raw)
                report({"valid": True, "object_type": "agent_list", "normalized": raw})
            elif obj_type == "scenario_list":
                from edsl.scenarios import ScenarioList
                ScenarioList.from_dict(raw)
                report({"valid": True, "object_type": "scenario_list", "normalized": raw})
            elif obj_type == "prompt":
                report(_validate_prompt(raw, warnings_list))
            else:
                error("VALIDATION_ERROR", "Could not determine object type from input.",
                       suggestion="Use --type to specify: question, survey, job, results, evaluation, file_tree, agent (persona), agent_list (persona_list), scenario_list, prompt.",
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
