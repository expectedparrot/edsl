"""Survey creation commands for the EDSL CLI."""

from __future__ import annotations

import csv
import json
import re
from pathlib import Path
import webbrowser

import click

from edsl.skills.randomization import guide_command as _guide_command, guides_for_brief

from .local_edit import LocalEditCommand
from .matrix_rows import matrix_row_warnings
from .schema import question_constructor_parameters

from edsl.cli_shared import (
    EXIT_ERROR,
    EXIT_USAGE,
    EXIT_VALIDATION,
    error,
    load_any_object,
    load_json_object,
    load_survey_docx,
    markdown_page,
    package_content_warning,
    output,
    private_output,
    raw_output_written,
    read_text_or_value,
    save_edsl_object,
)

from .option_order import review_option_order
from .results_answer_rows import recorded_type_warnings


_WORDING_COMMANDS = {"translation_worksheet": "ep surveys export-wording --help"}


def interview_options(command):
    command = click.option(
        "--interview-guide-file", type=click.Path(path_type=Path),
        help="Use the exact UTF-8 text of a file as the interviewer's guide.",
    )(command)
    return click.option("--max-turns", type=click.IntRange(min=1),
                        help="Maximum interviewer turns for an interview question.")(command)


def apply_interview_options(fields, question_type, guide_file, max_turns):
    if guide_file is None and max_turns is None:
        return
    if question_type != "interview":
        error("USAGE_ERROR", "Interview options require a question of type interview.", exit_code=EXIT_USAGE)
    for key, value in (("interview_guide", guide_file), ("max_turns", max_turns)):
        if value is None:
            continue
        if key in fields:
            error("USAGE_ERROR", f"{key} was specified twice.", exit_code=EXIT_USAGE)
        if key == "interview_guide":
            try:
                value = guide_file.read_bytes().decode("utf-8")
            except (OSError, UnicodeError) as exc:
                error("USAGE_ERROR", f"Cannot read the UTF-8 interview guide {guide_file}: {exc}", exit_code=EXIT_USAGE)
        fields[key] = value


def _routing_check_hint(survey, path):
    from shlex import join

    has_routing = survey.rule_collection.non_default_rules or survey.question_order["blocks"]
    if survey.question_sampling or not has_routing:
        return {}
    return {
        "path_check": {
            "instructions": (
                "Write expected paths from the research brief, including which follow-up each group should see. "
                "Keep those expectations when reviewing a replacement file. Each any_order step also checks the saved block is shuffled."
            ),
            "command_template": join(["ep", "surveys", "check-paths", "--cases", "EXPECTED_PATHS.json", "--", path]),
        }
    }


class SurveyEditCommand(LocalEditCommand):
    source_param = "survey_path"
    io_error = "SURVEY_EDIT_ERROR"


def register(surveys_group: click.Group) -> None:
    from .surveys_pretest import pretest
    from .survey_take import take

    surveys_group.add_command(pretest)
    surveys_group.add_command(take)

    from .survey_offline import archive_schema, export_offline, import_offline, offline_inventory

    for command in (archive_schema, export_offline, import_offline, offline_inventory):
        surveys_group.add_command(command)

    from .paper import export_pdf, fill_pdf_command, print_sheets_command
    surveys_group.add_command(export_pdf)
    surveys_group.add_command(print_sheets_command)
    surveys_group.add_command(fill_pdf_command, "fill-pdf")

    from .survey_draft_review import review_draft
    from .survey_diff import survey_diff
    from .survey_history_search import find_revisions
    from .survey_qsf import import_qsf_command

    surveys_group.add_command(import_qsf_command)

    surveys_group.add_command(survey_diff)
    surveys_group.add_command(review_draft)
    surveys_group.add_command(find_revisions)

    from .survey_answers import check_answers, menu_contract_guidance, response_schema

    surveys_group.add_command(check_answers)
    surveys_group.add_command(response_schema)

    from . import survey_edits
    from .questionnaire_review import register as register_questionnaire_review

    survey_edits.register(surveys_group)
    register_questionnaire_review(surveys_group)

    @surveys_group.command("export-docx")
    @click.argument("survey_path", type=click.Path(exists=True))
    @click.option("--output", "output_path", required=True, type=click.Path(), help="Output .docx file.")
    def export_docx(survey_path: str, output_path: str):
        """Export a Survey package or JSON file as a vendor-ready DOCX."""
        try:
            survey = _load_survey(survey_path)
            survey.to_docx(output_path)
            output({"object_type": "Survey", "source": survey_path, "saved": {"path": output_path, "format": "docx"}})
        except SystemExit:
            raise
        except Exception as e:
            error(
                "SURVEYS_DOCX_EXPORT_ERROR",
                str(e),
                suggestion="Check that the input is a Survey and python-docx is installed.",
                exit_code=EXIT_ERROR,
            )

    @surveys_group.command("export-wording")
    @click.argument("survey_path", type=click.Path(exists=True))
    @click.option("--output", "-o", "destination", required=True,
                  type=click.Path(dir_okay=False, path_type=Path), help="Translation worksheet (.csv).")
    @click.option("--source-heading", default="Source", show_default=True, help="Heading for the original wording.")
    @click.option("--translation-heading", default="Translation", show_default=True, help="Heading for the empty translation column.")
    def export_wording(survey_path, destination, source_heading, translation_heading):
        """Export survey wording to a blank translation worksheet in authored order.

        Includes named instructions, stems, matrix items, text choices and
        scale-point labels. Templates are copied as authored.
        """
        headers = ["ID", "Code", source_heading, translation_heading]
        if not all(h.strip() for h in headers) or len({h.strip().casefold() for h in headers}) != len(headers):
            error("USAGE_ERROR", "Choose distinct, nonblank headings including ID and Code.", exit_code=EXIT_USAGE)
        source = Path(survey_path).resolve()
        if destination.suffix.lower() != ".csv" or source == destination.resolve() or source in destination.resolve().parents:
            error("USAGE_ERROR", "Choose a separate .csv outside the source survey.", exit_code=EXIT_USAGE)
        try:
            survey = _load_survey(survey_path, preview=True)
            warnings = []
            count = 0
            with private_output(destination) as path, path.open("w", encoding="utf-8", newline="") as stream:
                writer = csv.writer(stream)
                writer.writerow(headers)
                for name, code, text in _wording_rows(survey, warnings):
                    writer.writerow([name, code, text, ""])
                    count += 1
            output({"path": str(destination), "row_count": count}, warnings=warnings)
        except OSError as exc:
            error("SURVEYS_WORDING_EXPORT_ERROR", str(exc), suggestion="Check the source and destination paths.",
                  exit_code=EXIT_ERROR)
        except (TypeError, ValueError) as exc:
            error("VALIDATION_ERROR", str(exc), exit_code=EXIT_VALIDATION)
        except Exception as exc:
            error("SURVEYS_WORDING_EXPORT_ERROR", str(exc), suggestion="Check that the input is a saved Survey.",
                  exit_code=EXIT_ERROR)

    @surveys_group.command("import-docx")
    @click.argument("docx_path", type=click.Path(exists=True))
    @click.option("--output", "output_path", required=True, help="Output Survey .ep package, JSON file, or '-' for raw JSON stdout.")
    def import_docx(docx_path: str, output_path: str):
        """Rebuild a Survey from an EDSL programming DOCX and its visible edits.

        Check a proof before saving with ep validate --file proof.docx.
        """
        try:
            survey = load_survey_docx(docx_path)
            saved = save_edsl_object(survey, output_path, object_type="Survey")
            if raw_output_written(saved):
                return
            _output_saved_survey(survey, saved)
        except SystemExit:
            raise
        except Exception as e:
            error(
                "SURVEYS_DOCX_IMPORT_ERROR",
                str(e),
                suggestion="Check that the input is a supported Survey DOCX and the output path is writable.",
                exit_code=EXIT_ERROR,
            )

    @surveys_group.command("review")
    @click.argument("survey_path", type=click.Path(exists=True))
    @click.option("--host", default="127.0.0.1", show_default=True, help="Host for the local review server.")
    @click.option("--port", default=8008, show_default=True, type=int, help="Port for the local review server.")
    @click.option("--browser/--no-browser", default=True, help="Open the review UI in a browser.")
    @click.option("--findings", type=click.Path(exists=True, dir_okay=False), help="Show a saved questionnaire audit and select edits.")
    def review_survey(survey_path: str, host: str, port: int, browser: bool, findings: str | None):
        """Serve a local UI for reading and commenting until interrupted.

        --no-browser suppresses the browser launch and still runs the server.
        To save the instrument for offline review and exit, use:

        \b
        ep open survey.ep --no-browser --output survey.html
        """
        try:
            import uvicorn

            from edsl.surveys.survey_review_server import create_review_app

            app = create_review_app(
                survey_path, review=load_json_object(findings) if findings else None
            )
            url = f"http://{host}:{port}"
            output(
                {
                    "url": url,
                    "survey_path": survey_path,
                    "message": "Starting survey review server. Press Ctrl+C to stop.",
                }
            )
            if browser:
                webbrowser.open(url)
            uvicorn.run(app, host=host, port=port, log_level="warning")
        except SystemExit:
            raise
        except Exception as e:
            error(
                "SURVEYS_REVIEW_ERROR",
                str(e),
                suggestion="For offline HTML use ep open SURVEY --no-browser --output survey.html. For the interactive review server, install the services extra and check the survey path.",
                exit_code=EXIT_ERROR,
            )

    @surveys_group.command("create")
    @interview_options
    @click.option("--question-type", required=True, help="Registered question type. See ep schema list for descriptions or use ep schema list --search WORD.")
    @click.option("--question-name", required=True, help="Question name.")
    @click.option("--question-text", required=True, help="Question wording. Use {{ prior.answer | verbatim }} to preserve literal template text in a quoted answer.")
    @click.option("--option", "options", multiple=True, help="Question option. Repeat for multiple-choice, checkbox, scale, or similar questions.")
    @click.option("--option-json", "json_options", multiple=True, help="Typed question option as JSON, e.g. 1, 1.5, or '{\"id\":1}'.")
    @click.option("--question-item", "question_items", multiple=True, help="One matrix row. Repeat for fixed rows. For one row per selected item, use --param 'question_items={{ used.answer }}'.")
    @click.option("--answer-key", "answer_keys", multiple=True, help="Answer key. Repeat for dict questions.")
    @click.option("--value-type", "value_types", multiple=True, help="Value type for dict answer keys. Repeat in answer-key order.")
    @click.option("--value-description", "value_descriptions", multiple=True, help="Description for dict answer keys. Repeat in answer-key order.")
    @click.option("--answer-template", default=None, help="Answer template JSON string or path for extract questions.")
    @click.option("--option-sample-size", type=int, help="Draw this many multiple_choice or checkbox options without replacement when the question is reached.")
    @click.option("--option-label", "option_labels", multiple=True, help="Option label as OPTION=LABEL. Repeat for linear scale/matrix or every fixed multiple-choice or budget key.")
    @click.option("--min-value", default=None, type=float, help="Lower bound for a numerical answer or per-option budget amount. For linear_scale, repeat --option-json for the scale points.")
    @click.option("--max-value", default=None, type=float, help="Upper bound for a numerical answer or per-option budget amount.")
    @click.option("--num-selections", default=None, type=int, help="Exact number of ranked selections.")
    @click.option("--min-selections", default=None, type=int, help="Minimum checkbox/top-k selections.")
    @click.option("--max-selections", default=None, type=int, help="Maximum checkbox/top-k selections.")
    @click.option("--budget-sum", default=None, type=int, help="Total budget for budget allocation questions.")
    @click.option("--min-list-items", default=None, type=int, help="Minimum number of list answer items.")
    @click.option("--max-list-items", default=None, type=int, help="Maximum number of list answer items.")
    @click.option("--top-k", default=None, type=int, help="Dropdown top-k search results.")
    @click.option("--permissive/--strict", default=None, help="Relax or enforce answer validation where supported.")
    @click.option("--use-code/--no-use-code", default=None, help="Use option indices instead of option text where supported.")
    @click.option("--include-comment/--no-include-comment", default=None, help="Include or omit answer comments where supported.")
    @click.option("--answering-instructions", default=None, help="Custom answering instructions or path.")
    @click.option("--question-presentation", default=None, help="Custom question presentation template or path.")
    @click.option("--param", "params", multiple=True, help="Escape hatch: extra constructor param as KEY=JSON.")
    @click.option("--question-json", default=None, help="Question spec JSON string or path. Merged after direct flags.")
    @click.option("--output", "-o", "output_path", required=True, help="Output .ep package, serialized file, or '-' for raw JSON stdout.")
    def create_survey(question_type: str, question_name: str, question_text: str, options: tuple[str, ...], json_options: tuple[str, ...], question_items: tuple[str, ...], answer_keys: tuple[str, ...], value_types: tuple[str, ...], value_descriptions: tuple[str, ...], answer_template: str | None, option_labels: tuple[str, ...], option_sample_size: int | None, min_value: float | None, max_value: float | None, num_selections: int | None, min_selections: int | None, max_selections: int | None, budget_sum: int | None, min_list_items: int | None, max_list_items: int | None, top_k: int | None, permissive: bool | None, use_code: bool | None, include_comment: bool | None, answering_instructions: str | None, question_presentation: str | None, params: tuple[str, ...], interview_guide_file: Path | None, max_turns: int | None, question_json: str | None, output_path: str):
        """Create a Survey with one question.

        \b
        Examples:
          ep surveys create --question-type free_text --question-name q0 --question-text "What is your name?" --output survey.ep
          ep surveys create --question-type linear_scale --question-name interest --question-text "Rate your interest in {{ scenario.item }}." --option-json 1 --option-json 2 --option-json 3 --option-json 4 --option-json 5 --output survey.ep
          ep surveys create --question-type numerical --question-name age --question-text "Age?" --min-value 18 --max-value 99 --output survey.ep
          ep surveys create --question-type matrix --question-name prefs --question-text "Rate these." --question-item price --question-item quality --option-json 1 --option-json 5 --option-label 1=Low --option-label 5=High --output survey.ep
          ep surveys create --question-type extract --question-name details --question-text "Extract details." --answer-template '{"name":"example","age":0}' --output survey.ep
        """
        try:
            from edsl.surveys import Survey

            question = _build_question_from_fields(
                question_type=question_type,
                question_name=question_name,
                question_text=question_text,
                options=options,
                json_options=json_options,
                question_items=question_items,
                answer_keys=answer_keys,
                value_types=value_types,
                value_descriptions=value_descriptions,
                answer_template=answer_template,
                option_labels=option_labels,
                option_sample_size=option_sample_size,
                min_value=min_value,
                max_value=max_value,
                num_selections=num_selections,
                min_selections=min_selections,
                max_selections=max_selections,
                budget_sum=budget_sum,
                min_list_items=min_list_items,
                max_list_items=max_list_items,
                top_k=top_k,
                permissive=permissive,
                use_code=use_code,
                include_comment=include_comment,
                answering_instructions=answering_instructions,
                question_presentation=question_presentation,
                params=params,
                interview_guide_file=interview_guide_file,
                max_turns=max_turns,
                question_json=question_json,
            )
            survey = Survey(questions=[question])
            saved = save_edsl_object(survey, output_path, object_type="Survey")
            if raw_output_written(saved):
                return
            _output_saved_survey(survey, saved)
        except SystemExit:
            raise
        except Exception as e:
            error(
                "SURVEYS_CREATE_ERROR",
                str(e),
                suggestion="Check the question fields and output path.",
                exit_code=EXIT_ERROR,
            )

    @surveys_group.command("add-question", cls=SurveyEditCommand)
    @interview_options
    @click.argument("survey_path")
    @click.option("--question-type", required=True, help="Registered question type. See ep schema list for descriptions or use ep schema list --search WORD.")
    @click.option("--question-name", required=True, help="Question name.")
    @click.option("--question-text", required=True, help="Question wording. Use {{ prior.answer | verbatim }} to preserve literal template text in a quoted answer.")
    @click.option("--option", "options", multiple=True, help="Question option. Repeat for multiple-choice, checkbox, scale, or similar questions.")
    @click.option("--option-json", "json_options", multiple=True, help="Typed question option as JSON, e.g. 1, 1.5, or '{\"id\":1}'.")
    @click.option("--question-item", "question_items", multiple=True, help="One matrix row. Repeat for fixed rows. For one row per selected item, use --param 'question_items={{ used.answer }}'.")
    @click.option("--answer-key", "answer_keys", multiple=True, help="Answer key. Repeat for dict questions.")
    @click.option("--value-type", "value_types", multiple=True, help="Value type for dict answer keys. Repeat in answer-key order.")
    @click.option("--value-description", "value_descriptions", multiple=True, help="Description for dict answer keys. Repeat in answer-key order.")
    @click.option("--answer-template", default=None, help="Answer template JSON string or path for extract questions.")
    @click.option("--option-sample-size", type=int, help="Draw this many multiple_choice or checkbox options without replacement when the question is reached.")
    @click.option("--option-label", "option_labels", multiple=True, help="Option label as OPTION=LABEL. Repeat for linear scale/matrix or every fixed multiple-choice or budget key.")
    @click.option("--min-value", default=None, type=float, help="Lower bound for a numerical answer or per-option budget amount. For linear_scale, repeat --option-json for the scale points.")
    @click.option("--max-value", default=None, type=float, help="Upper bound for a numerical answer or per-option budget amount.")
    @click.option("--num-selections", default=None, type=int, help="Exact number of ranked selections.")
    @click.option("--min-selections", default=None, type=int, help="Minimum checkbox/top-k selections.")
    @click.option("--max-selections", default=None, type=int, help="Maximum checkbox/top-k selections.")
    @click.option("--budget-sum", default=None, type=int, help="Total budget for budget allocation questions.")
    @click.option("--min-list-items", default=None, type=int, help="Minimum number of list answer items.")
    @click.option("--max-list-items", default=None, type=int, help="Maximum number of list answer items.")
    @click.option("--top-k", default=None, type=int, help="Dropdown top-k search results.")
    @click.option("--permissive/--strict", default=None, help="Relax or enforce answer validation where supported.")
    @click.option("--use-code/--no-use-code", default=None, help="Use option indices instead of option text where supported.")
    @click.option("--include-comment/--no-include-comment", default=None, help="Include or omit answer comments where supported.")
    @click.option("--answering-instructions", default=None, help="Custom answering instructions or path.")
    @click.option("--question-presentation", default=None, help="Custom question presentation template or path.")
    @click.option("--param", "params", multiple=True, help="Escape hatch: extra constructor param as KEY=JSON.")
    @click.option("--question-json", default=None, help="Question spec JSON string or path. Merged after direct flags.")
    @click.option("--index", default=None, type=int, help="Insert question at this zero-based index. Defaults to append.")
    @click.option("--replace", is_flag=True, default=False, help="Replace an existing question with the same --question-name.")
    @click.option("--output", "-o", "output_path", default=None, help="Output .ep package, serialized file, or '-' for raw JSON stdout. Defaults to SURVEY_PATH.")
    def add_question(survey_path: str, question_type: str, question_name: str, question_text: str, options: tuple[str, ...], json_options: tuple[str, ...], question_items: tuple[str, ...], answer_keys: tuple[str, ...], value_types: tuple[str, ...], value_descriptions: tuple[str, ...], answer_template: str | None, option_labels: tuple[str, ...], option_sample_size: int | None, min_value: float | None, max_value: float | None, num_selections: int | None, min_selections: int | None, max_selections: int | None, budget_sum: int | None, min_list_items: int | None, max_list_items: int | None, top_k: int | None, permissive: bool | None, use_code: bool | None, include_comment: bool | None, answering_instructions: str | None, question_presentation: str | None, params: tuple[str, ...], interview_guide_file: Path | None, max_turns: int | None, question_json: str | None, index: int | None, replace: bool, output_path: str | None):
        """Add one question to an existing Survey.

        \b
        Examples:
          ep surveys add-question survey.ep --question-type multiple_choice --question-name q1 --question-text "Pick one." --option A --option B
          ep surveys add-question survey.ep --question-type interview --question-name followup --question-text "Tell us about your experience." --question-json '{"interview_guide":"Ask why they chose {{ rating.answer }}."}'
          ep surveys add-question survey.ep --question-type top_k --question-name top --question-text "Top two?" --option A --option B --option C --min-selections 2 --max-selections 2

        \b
        Offer only the choices selected earlier and verify the reopened survey:
          ep surveys create --question-type checkbox --question-name priorities --question-text "Which two matter most?" --option Lighting --option Signage --option Cleanliness --min-selections 2 --max-selections 2 --output priorities.ep
          ep surveys add-question priorities.ep --question-type multiple_choice --question-name favorite --question-text "Which is your favorite?" --question-json '{"question_options":"{{ priorities.answer }}"}'
          python -c "from edsl import Survey; q = Survey.git.load('priorities.ep', sync_coop=False).get('favorite'); selected = ['Lighting', 'Signage']; assert q.render({'priorities': {'answer': selected}}).question_options == selected"
        """
        try:
            survey = _load_survey(survey_path, preview=True)
            question = _build_question_from_fields(
                question_type=question_type,
                question_name=question_name,
                question_text=question_text,
                options=options,
                json_options=json_options,
                question_items=question_items,
                answer_keys=answer_keys,
                value_types=value_types,
                value_descriptions=value_descriptions,
                answer_template=answer_template,
                option_labels=option_labels,
                option_sample_size=option_sample_size,
                min_value=min_value,
                max_value=max_value,
                num_selections=num_selections,
                min_selections=min_selections,
                max_selections=max_selections,
                budget_sum=budget_sum,
                min_list_items=min_list_items,
                max_list_items=max_list_items,
                top_k=top_k,
                permissive=permissive,
                use_code=use_code,
                include_comment=include_comment,
                answering_instructions=answering_instructions,
                question_presentation=question_presentation,
                params=params,
                interview_guide_file=interview_guide_file,
                max_turns=max_turns,
                question_json=question_json,
            )
            if replace:
                if question_name not in survey.question_names:
                    error(
                        "QUESTION_NOT_FOUND",
                        f"Cannot replace missing question: {question_name}",
                        suggestion="Use add-question without --replace to add a new question.",
                        exit_code=EXIT_USAGE,
                    )
                existing_index = survey.question_name_to_index[question_name]
                survey = survey_edits.replace_question(survey, question_name, question)
                if index is not None and index != existing_index:
                    survey = survey.move_question(question_name, index)
            else:
                survey = survey.add_question(question, index=index)
            saved = _save_survey_edit(survey, output_path or survey_path)
            if raw_output_written(saved):
                return
            _output_saved_survey(survey, saved)
        except SystemExit:
            raise
        except Exception as e:
            error(
                "SURVEYS_ADD_QUESTION_ERROR",
                str(e),
                suggestion="Check the survey path, question fields, and output path.",
                exit_code=EXIT_ERROR,
            )

    @surveys_group.command("add-instruction", cls=SurveyEditCommand)
    @click.argument("survey_path")
    @click.option("--name", required=True, help="Instruction name.")
    @click.option("--text", required=True, help="Instruction text or path to a text file.")
    @click.option("--preamble", default="You were given the following instructions:", show_default=True, help="Instruction preamble.")
    @click.option("--output", "-o", "output_path", default=None, help="Output .ep package, serialized file, or '-' for raw JSON stdout. Defaults to SURVEY_PATH.")
    @click.option("--before", metavar="QUESTION", help="Insert immediately before this question. Defaults to appending the instruction.")
    @click.option("--for-question", "target_questions", multiple=True, metavar="QUESTION",
                  help="Show the instruction only at these named questions. Repeat for more questions.")
    def add_instruction(survey_path: str, name: str, text: str, preamble: str, output_path: str | None,
                        before: str | None, target_questions: tuple[str, ...]):
        """Add a reminder to selected questions or a survey section.

        Example:
          ep surveys add-instruction survey.ep --name intro --text instructions.txt
          ep surveys add-instruction survey.ep --name cue --text cue.txt --for-question first --for-question revised
        """
        try:
            from edsl.instructions import Instruction

            survey = _load_survey(survey_path, preview=True)
            instruction = Instruction(name=name, text=read_text_or_value(text), preamble=preamble)
            if name in survey.question_names or name in survey._instruction_names_to_instructions:
                error("VALIDATION_ERROR", f"A survey item named {name!r} already exists.",
                      suggestion="Use ep surveys update-instruction for an existing named reminder, or choose a new name.", exit_code=EXIT_VALIDATION)
            if target_questions:
                if before is not None:
                    error("USAGE_ERROR", "Choose --for-question or --before.", exit_code=EXIT_USAGE)
                survey = _scoped_instruction(survey, instruction, target_questions)
            elif before is None:
                survey.add_instruction(instruction)
            else:
                if before not in survey.question_names:
                    error("VALIDATION_ERROR", f"Unknown question {before!r}.", exit_code=EXIT_VALIDATION)
                data = survey.to_dict()
                items = data["questions"]
                index = next(i for i, item in enumerate(items) if item.get("question_name") == before)
                items.insert(index, instruction.to_dict())
                survey = type(survey).from_dict(data)
            _save_instruction(survey, output_path or survey_path, name)
        except SystemExit:
            raise
        except Exception as e:
            error(
                "SURVEYS_ADD_INSTRUCTION_ERROR",
                str(e),
                suggestion="Check the survey path and instruction fields.",
                exit_code=EXIT_ERROR,
            )

    @surveys_group.command("update-instruction", cls=SurveyEditCommand)
    @click.argument("survey_path", type=click.Path(exists=True, dir_okay=False))
    @click.argument("name")
    @click.option("--text", help="Replace the wording with this text or the contents of this file.")
    @click.option("--preamble", help="Replace the instruction preamble.")
    @click.option("--for-question", "target_questions", multiple=True, metavar="QUESTION",
                  help="Replace the scope with these named questions. Repeat to select several.")
    @click.option("--output", "-o", "output_path", help="Save a separate survey, or '-' for raw JSON. Defaults to an in-place edit.")
    def update_instruction(survey_path, name, text, preamble, target_questions, output_path):
        """Revise an existing reminder's wording or the questions where it applies.

        Without --for-question the previous instruction placement and scope are preserved.

        \b
        ep surveys update-instruction fleet.ep period --text weekly.txt --for-question miles --for-question fuel -o weekly.ep
        """
        from edsl.instructions import Instruction

        if text is None and preamble is None and not target_questions:
            error("USAGE_ERROR", "Supply --text, --preamble, or --for-question.", exit_code=EXIT_USAGE)
        try:
            survey = _load_survey(survey_path, preview=True)
            current = survey._instruction_names_to_instructions.get(name)
            if not isinstance(current, Instruction):
                available = [i.name for i in survey._instruction_names_to_instructions.values() if isinstance(i, Instruction)]
                error("VALIDATION_ERROR", f"Unknown named instruction {name!r}.",
                      suggestion="Choose an existing instruction or use ep surveys add-instruction.",
                      details=[{"available_instructions": available}], exit_code=EXIT_VALIDATION)
            revised = Instruction(name, current.text if text is None else read_text_or_value(text),
                                  current.preamble if preamble is None else preamble)
            if target_questions:
                survey = _scoped_instruction(survey, revised, target_questions)
            else:
                # Keep all placements and shared change markers for a wording-only edit.
                current.text = revised.text
                current.preamble = revised.preamble
            _save_instruction(survey, output_path or survey_path, name)
        except Exception as exc:
            error("SURVEYS_UPDATE_INSTRUCTION_ERROR", str(exc), exit_code=EXIT_ERROR)

    @surveys_group.command("set-memory", cls=SurveyEditCommand)
    @click.argument("survey_path")
    @click.option("--full", "full_memory", is_flag=True, default=False, help="Remember all prior questions for each later question.")
    @click.option("--lags", type=int, help="Replace memory with the preceding N questions in saved order. Zero clears memory.")
    @click.option("--target", "targeted_memory", multiple=True, help="Targeted memory as FOCAL=PRIOR. Repeat for multiple prior questions.")
    @click.option("--clear-for", "clear_for", multiple=True, metavar="FOCAL", help="Clear all prior answers recalled by this question. Repeat for other questions.")
    @click.option("--forget", multiple=True, metavar="FOCAL=PRIOR", help="Remove just this prior answer from the focal question's memory. Repeat as needed.")
    @click.option("--output", "-o", "output_path", default=None, help="Output .ep package, serialized file, or '-' for raw JSON stdout. Defaults to SURVEY_PATH.")
    def set_memory(
        survey_path: str,
        full_memory: bool,
        lags: int | None,
        targeted_memory: tuple[str, ...],
        clear_for: tuple[str, ...],
        forget: tuple[str, ...],
        output_path: str | None,
    ):
        """Configure which prior answers each simulated respondent sees.

        Start with --full or --lags N, then apply --clear-for, --forget and --target.
        Explicit answer piping in question text is independent of memory.

        \b
        Examples:
          ep surveys set-memory survey.ep --full
          ep surveys set-memory diary.ep --lags 2 --output rehearsal.ep
          ep surveys set-memory survey.ep --target q2=q0 --target q2=q1
          ep surveys set-memory survey.ep --clear-for q1 --forget q2=q0 --output revised.ep
        """
        if lags is not None and (full_memory or lags < 0):
            error("USAGE_ERROR", "Choose either --full or --lags with a non-negative count.", exit_code=EXIT_USAGE)
        if not any((full_memory, lags is not None, targeted_memory, clear_for, forget)):
            error("USAGE_ERROR", "Provide --full, --lags, --target, --clear-for, or --forget.", exit_code=EXIT_USAGE)
        try:
            survey = _load_survey(survey_path, preview=True)
            if full_memory:
                survey.set_full_memory_mode()
            elif lags is not None:
                survey.set_lagged_memory(lags)
            for focal_question in clear_for:
                survey.memory_plan.clear_memory_for(focal_question)
            for focal_question, prior_questions in _parse_pairs(forget).items():
                for prior in prior_questions:
                    survey.memory_plan.forget_prior_answer(focal_question, prior)
            for focal_question, prior_questions in _parse_pairs(targeted_memory).items():
                for prior in prior_questions:
                    if prior not in survey.memory_plan.get(focal_question, ()):
                        survey.add_targeted_memory(focal_question, prior)
            # Validate after exceptions: a targeted clear can make a window compatible.
            from edsl.surveys.exceptions import SurveyError

            sampling = survey.question_sampling
            order = survey.question_order
            try:
                if sampling is not None:
                    survey._validate_question_sampling(sampling)
                if order["blocks"]:
                    survey._validate_question_order(order)
            except SurveyError as exc:
                error("VALIDATION_ERROR", str(exc).splitlines()[0],
                      suggestion="Use --clear-for or --forget to remove the conflicting memory dependency.",
                      exit_code=EXIT_VALIDATION)
            saved = _save_survey_edit(survey, output_path or survey_path)
            if raw_output_written(saved):
                return
            output(_survey_summary(survey, saved=saved))
        except SystemExit:
            raise
        except Exception as e:
            error(
                "SURVEYS_SET_MEMORY_ERROR",
                str(e),
                suggestion="Check the survey path and question names.",
                exit_code=EXIT_ERROR,
            )

    @surveys_group.command("set-option-randomization", cls=SurveyEditCommand)
    @click.argument("survey_path")
    @click.option(
        "--question",
        "question_names",
        multiple=True,
        help="Question whose answer options, including dynamically resolved lists, should be shuffled. Repeat for multiple questions.",
    )
    @click.option(
        "--pin-options",
        "pin_options_json",
        default=None,
        help="JSON object (or path to one) mapping question names to option values kept in their original positions.",
    )
    @click.option("--add", is_flag=True, help="Add shuffle targets and pins while retaining the existing policy. The default replaces the policy.")
    @click.option("--clear", is_flag=True, help="Clear option randomization and pinned options.")
    @click.option("--output", "-o", "output_path", default=None, help="Output .ep package, serialized file, or '-' for raw JSON stdout. Defaults to SURVEY_PATH.")
    def set_option_randomization(
        survey_path: str,
        question_names: tuple[str, ...],
        pin_options_json: str | None,
        clear: bool,
        add: bool,
        output_path: str | None,
    ):
        """Shuffle the order of answer choices for each interview.

        To sample a subset per interview, keep the multiple-choice option
        source and run ep surveys update-question survey.ep q0 --patch
        '{"option_sample_size":2}'. Sampling also randomizes the order.

        \b
        Examples:
          ep surveys set-option-randomization survey.ep --question q0
          ep surveys set-option-randomization survey.ep --question q0 --pin-options '{"q0":["Other"]}'
          ep surveys set-option-randomization survey.ep --add --question stall --pin-options '{"stall":["No preference"]}'
          ep surveys set-option-randomization survey.ep --clear
        """
        if clear and (add or question_names or pin_options_json):
            error("USAGE_ERROR", "--clear cannot be combined with --add, --question or --pin-options.", exit_code=EXIT_USAGE)
        if not clear and not question_names:
            error("USAGE_ERROR", "Provide at least one --question or use --clear.", exit_code=EXIT_USAGE)
        if len(set(question_names)) != len(question_names):
            error("USAGE_ERROR", "Each --question may be provided only once.", exit_code=EXIT_USAGE)

        try:
            survey = _load_survey(survey_path, preview=True)
            previous_questions = list(survey.questions_to_randomize or [])
            previous_pins = dict(survey.options_to_pin or {})
            warnings = []
            pin_options = {}
            if clear:
                survey.questions_to_randomize = []
                survey.options_to_pin = {}
            else:
                known_questions = survey.question_names_to_questions()
                for question_name in question_names:
                    question = known_questions.get(question_name)
                    if question is None:
                        error("UNKNOWN_QUESTION", f"Unknown survey question: {question_name}", exit_code=EXIT_VALIDATION)
                    if not hasattr(question, "question_options"):
                        error("INVALID_RANDOMIZATION_TARGET", f"Question {question_name!r} has no answer options to randomize.", exit_code=EXIT_VALIDATION)

                pin_options = load_json_object(pin_options_json) if pin_options_json else {}
                for question_name, values in pin_options.items():
                    if question_name not in question_names:
                        error("INVALID_PINNED_OPTIONS", f"Pinned options were supplied for {question_name!r}, but it is not listed with --question.", exit_code=EXIT_VALIDATION)
                    if not isinstance(values, list):
                        error("INVALID_PINNED_OPTIONS", f"Pinned options for {question_name!r} must be a JSON list.", exit_code=EXIT_VALIDATION)

                if add:
                    survey.questions_to_randomize = list(dict.fromkeys([*previous_questions, *question_names]))
                    combined = {name: list(values) for name, values in previous_pins.items()}
                    for name, values in pin_options.items():
                        pins = combined.setdefault(name, [])
                        for value in values:
                            if value not in pins:
                                pins.append(value)
                    survey.options_to_pin = combined
                else:
                    removed = [q for q in previous_questions if q not in question_names]
                    unpinned = [q for q, values in previous_pins.items()
                                if any(v not in pin_options.get(q, []) for v in values)]
                    if removed or unpinned:
                        warnings.append(
                            f"Replaced the option-order policy. Removed shuffle targets: {removed}. "
                            f"Removed pinned options from: {unpinned}. "
                            "Use --add on the original survey to retain existing targets and pins."
                        )
                    survey.questions_to_randomize = list(question_names)
                    survey.options_to_pin = pin_options

            option_scope, option_findings = review_option_order(survey)
            invalid = [f for f in option_findings if f["code"] == "UNKNOWN_PINNED_OPTION"
                       and f["label"] in pin_options.get(f["question"], [])]
            if invalid:
                error("INVALID_PINNED_OPTIONS", "Some requested pins match no fixed choice.",
                      suggestion="Use the exact current choice values shown in the error details.",
                      details=invalid, exit_code=EXIT_VALIDATION)
            saved = _save_survey_edit(survey, output_path or survey_path)
            if raw_output_written(saved):
                return
            output({**_survey_summary(survey, saved=saved), "option_order_check": option_scope}, warnings=[*warnings, *option_findings])
        except SystemExit:
            raise
        except Exception as e:
            error(
                "SURVEYS_SET_OPTION_RANDOMIZATION_ERROR",
                str(e),
                suggestion="Check the survey path, question names, pinned option JSON, and output path.",
                exit_code=EXIT_ERROR,
            )

    @surveys_group.command("set-question-sampling", cls=SurveyEditCommand)
    @click.argument("survey_path")
    @click.option(
        "--eligible-question",
        "eligible_questions",
        multiple=True,
        required=True,
        help="A question eligible for sampling. Repeat for each question.",
    )
    @click.option(
        "--sample-size", required=True, type=int, help="Exact number selected from the eligible set."
    )
    @click.option(
        "--required-question",
        "required_questions",
        multiple=True,
        help="Eligible question that must be selected. Repeat as needed.",
    )
    @click.option("--output", "output_path", default=None, help="Output path; defaults to SURVEY_PATH.")
    def set_question_sampling(
        survey_path: str,
        eligible_questions: tuple[str, ...],
        sample_size: int,
        required_questions: tuple[str, ...],
        output_path: str | None,
    ):
        """Draw a subset of whole questions from the survey.

        For a subset of choices inside a question, inspect that type's settings
        with ep schema show --question-type multiple_choice. Apply a supported
        field with ep surveys update-question --patch.
        """
        try:
            survey = _load_survey(survey_path, preview=True)
            survey.sample_questions(
                list(eligible_questions),
                sample_size,
                required_questions=list(required_questions),
            )
            saved = _save_survey_edit(survey, output_path or survey_path)
            if raw_output_written(saved):
                return
            output(_survey_summary(survey, saved=saved))
        except SystemExit:
            raise
        except Exception as e:
            error(
                "SURVEYS_SAMPLING_ERROR",
                str(e),
                suggestion=(
                    "Check that the sample size is feasible and eligible questions "
                    "have supported dependency relationships."
                ),
                exit_code=EXIT_ERROR,
            )

    @surveys_group.command("add-question-group", cls=SurveyEditCommand)
    @click.argument("survey_path")
    @click.option("--name", "group_name", required=True, help="Question group name.")
    @click.option("--start", "start_question", required=True, help="First question in the group.")
    @click.option("--end", "end_question", required=True, help="Last question in the group.")
    @click.option("--output", "-o", "output_path", default=None, help="Output .ep package, serialized file, or '-' for raw JSON stdout. Defaults to SURVEY_PATH.")
    def add_question_group(survey_path: str, group_name: str, start_question: str, end_question: str, output_path: str | None):
        """Add a named contiguous question group.

        Example:
          ep surveys add-question-group survey.ep --name demographics --start age --end income
        """
        try:
            survey = _load_survey(survey_path, preview=True)
            survey = survey.add_question_group(start_question, end_question, group_name)
            saved = _save_survey_edit(survey, output_path or survey_path)
            if raw_output_written(saved):
                return
            output(_survey_summary(survey, saved=saved))
        except SystemExit:
            raise
        except Exception as e:
            error(
                "SURVEYS_ADD_QUESTION_GROUP_ERROR",
                str(e),
                suggestion="Check the survey path, question names, and group name.",
                exit_code=EXIT_ERROR,
            )

    @surveys_group.command("add-question-order-block", cls=SurveyEditCommand)
    @click.argument("survey_path")
    @click.option(
        "--name", "block_name", required=True, help="Stable name for this randomization block."
    )
    @click.option(
        "--question",
        "questions",
        multiple=True,
        required=True,
        help="Question name in declared order. Repeat for each block member.",
    )
    @click.option(
        "--output",
        "output_path",
        default=None,
        help="Output package or file; defaults to SURVEY_PATH.",
    )
    @click.option(
        "--fixed-page-slots", is_flag=True,
        help="Shuffle only the listed slots inside existing page groups. Other prompts stay fixed.",
    )
    @click.option(
        "--follow-order-of", default=None,
        help="Match the positions of an earlier equal-sized --fixed-page-slots shuffle.",
    )
    def add_question_order_block(
        survey_path: str,
        follow_order_of: str | None,
        fixed_page_slots: bool,
        block_name: str,
        questions: tuple[str, ...],
        output_path: str | None,
    ):
        """Shuffle independent questions per interview.

        By default the questions are contiguous. For nonadjacent slots, define
        page groups first and use --fixed-page-slots. Give repeated prompts
        distinct question names. See ep skills show edsl-surveys --reference
        references/page-slots.md to sample one prompt between shuffled ratings
        with equal odds or balanced reservations. Keep the sampled alternatives
        outside the shuffle and use a separate draw to choose one.
        """
        try:
            survey = _load_survey(survey_path, preview=True)
            survey.randomize_question_order(
                block_name, list(questions), fixed_page_slots=fixed_page_slots,
                follow_order_of=follow_order_of,
            )
            saved = _save_survey_edit(survey, output_path or survey_path)
            if raw_output_written(saved):
                return
            output(_survey_summary(survey, saved=saved))
        except SystemExit:
            raise
        except Exception as e:
            error(
                "SURVEYS_ORDER_BLOCK_ERROR",
                str(e),
                suggestion=(
                    "Use at least two contiguous, independent question names "
                    "in declared order."
                ),
                exit_code=EXIT_ERROR,
            )

    @surveys_group.command("set-block-order", cls=SurveyEditCommand)
    @click.argument("survey_path")
    @click.option(
        "--name",
        "order_name",
        help="Name of the block order. Required with --blocks; with --clear, clears only this order.",
    )
    @click.option(
        "--blocks",
        help="JSON object mapping block names to questions in authored order.",
    )
    @click.option(
        "--sample-size", type=click.IntRange(min=1),
        help="Draw this many whole blocks uniformly without replacement. Omit to show all.",
    )
    @click.option(
        "--allowed-orders",
        help="JSON list of permitted block sequences. Defaults to all permutations.",
    )
    @click.option(
        "--output",
        "output_path",
        help="Output package or file. Defaults to SURVEY_PATH.",
    )
    @click.option(
        "--clear", is_flag=True, help="Restore the authored order of whole blocks."
    )
    def set_block_order(
        survey_path, order_name, blocks, allowed_orders, sample_size, output_path, clear
    ):
        """Shuffle whole blocks or sample a fixed number of blocks.

        A survey can have several named block orders. A second order must sit
        inside one block of the first or apart from it. An inner sample runs
        only when its parent block is selected. Use --allowed-orders only
        when showing every block. For balanced QSF draws, use import-qsf
        with --allocation-scope. For examples built from scratch, see
        ep skills show edsl-surveys --reference references/nested-shuffles.md
        ep skills show edsl-surveys --reference references/nested-randomizers.md
        ep skills show edsl-surveys --reference references/shuffled-follow-ups.md
        and ep skills show edsl-shared-state --reference references/balanced-randomizers.md.

        
        ep surveys set-block-order survey.ep --name sections --blocks '{"a":["a1","a2"],"b":["b1"]}'
        ep surveys set-block-order survey.ep --name pages --sample-size 1 --blocks '{"p1":["a1"],"p2":["a2"]}'
        ep surveys set-block-order survey.ep --clear --name pages
        """
        if sample_size is not None and (clear or allowed_orders is not None):
            error(
                "USAGE_ERROR",
                "--sample-size cannot be combined with --clear or --allowed-orders.",
                exit_code=EXIT_USAGE,
            )
        if (clear and (blocks is not None or allowed_orders is not None)) or (
            not clear and (blocks is None or order_name is None)
        ):
            error(
                "USAGE_ERROR",
                "Supply --name and --blocks with optional --sample-size or --allowed-orders, or "
                "--clear with optional --name.",
                exit_code=EXIT_USAGE,
            )
        try:
            survey = _load_survey(survey_path, preview=True)
            if clear:
                survey.clear_block_order(order_name)
            else:
                survey.randomize_block_order(
                    order_name,
                    load_json_object(blocks),
                    sample_size=sample_size,
                    allowed_orders=(
                        json.loads(read_text_or_value(allowed_orders))
                        if allowed_orders
                        else None
                    ),
                )
            saved = _save_survey_edit(survey, output_path or survey_path)
            if not raw_output_written(saved):
                output(_survey_summary(survey, saved=saved))
        except Exception as e:
            error(
                "SURVEYS_BLOCK_ORDER_ERROR",
                str(e),
                suggestion=(
                    "List adjacent blocks in authored order. The sample size cannot exceed the block count."
                    if sample_size is not None else
                    "List adjacent blocks in declared survey order and include every block once in each allowed order."
                ),
                exit_code=EXIT_VALIDATION,
            )

    @surveys_group.command("randomization-guides")
    @click.option("--brief", help="Rank matching examples by design terms in a survey description.")
    def randomization_guides(brief):
        """Find a randomization design from a brief before creating a survey.

        Run the matching show_command for the construction and rehearsal
        instructions. For a saved survey, use ep surveys show instead.

        In the brief, specify who qualifies for the draw, what can move
        within each arm, and whether counts must balance across people.
        For example, try --brief "Screen first, then randomly assign one arm".

        Specify which counts are shared and where a fixed question belongs.
        Try --brief "Balance treatment assignments by age group" or
        --brief "Shuffle pages and the questions on each page but keep the last question fixed".

        Without --brief, list all examples. Matches are keyword suggestions
        and may cover only part of a design.
        """
        guides = guides_for_brief(brief)
        output({"guides": guides})

    @surveys_group.command("show")
    @click.argument("survey_path")
    @click.option(
        "--markdown",
        is_flag=True,
        help="Print a readable Markdown questionnaire directly to stdout.",
    )
    @click.option(
        "--with-question-names",
        is_flag=True,
        help="Include the question name in each Markdown heading.",
    )
    @click.option(
        "--with-question-types",
        is_flag=True,
        help="Include the registered type in each Markdown heading.",
    )
    @click.option(
        "--expand-options",
        is_flag=True,
        help="Show every dropdown choice in Markdown. Defaults to the first five.",
    )
    @click.option(
        "--page", type=int, help="One-based Markdown page (default 1 when paging)."
    )
    @click.option(
        "--page-size",
        "--page_size",
        type=int,
        help="Questions per Markdown page (default 10 when paging).",
    )
    def show_survey(
        survey_path: str,
        markdown: bool,
        with_question_names: bool,
        with_question_types: bool,
        expand_options: bool,
        page: int | None,
        page_size: int | None,
    ):
        """Read questions and routing from a local Survey, Jobs, or Results object, or a shared owner/alias.

        For nested draws, block_order_parents maps inner orders to their
        enclosing blocks. Inspect question_order for sampling and presentation
        and balanced_allocations for built-in shared-state reservations.
        For distinct draws, compare round_id and uniform across reservations
        on the same state_id and machine.
        For a draw filtered by a question answer, eligible_question names
        the source of the candidate list. Use Results for actual assignments.
        Run the commands in randomization_guides for matching build and
        rehearsal examples.

        \b
        Examples:
          ep surveys show survey.ep
          ep surveys show owner/alias
          ep humanize schema validate --survey survey.ep --schema settings.json
          ep surveys show survey.ep --markdown
          ep surveys show results.ep --markdown --with-question-names
          ep surveys show survey.ep --markdown --with-question-names --with-question-types
        """
        try:
            paging = page is not None or page_size is not None
            if (
                with_question_names or with_question_types or expand_options or paging
            ) and not markdown:
                error(
                    "USAGE_ERROR",
                    "Questionnaire display options require --markdown.",
                    exit_code=EXIT_USAGE,
                )
            source, survey = _read_stored_survey(survey_path)
            if markdown:
                flags = dict(
                    with_question_names=with_question_names,
                    with_question_types=with_question_types,
                    expand_options=expand_options,
                )
                if paging:
                    rendered = markdown_page(survey, page, page_size, **flags)
                else:
                    rendered = survey.to_markdown(style="questionnaire", **flags)
                click.echo(rendered)
                return
            mismatch = package_content_warning(source, survey_path)
            data = {"source_object_type": type(source).__name__}
            if source is survey and Path(survey_path).is_file():
                data.update(_routing_check_hint(survey, survey_path))

                data.update(menu_contract_guidance(survey_path, survey.questions))
            if source is survey and survey.question_groups and Path(survey_path).is_file():
                from shlex import join

                path = f"./{survey_path}" if survey_path.startswith("-") else survey_path
                data["grouped_presentation"] = {
                    "group_count": len(survey.question_groups),
                    "description": "With grouped web presentation, each visible group is one screen. "
                    "Review the configured screens and assistant permissions with schema validate. "
                    "Use check-paths for a specific visitor's route.",
                    "review_web_settings": join([
                        "ep", "humanize", "schema", "validate", "--survey", path, "--schema", "SETTINGS.json",
                    ]),
                    "command_template": join([
                        "ep", "surveys", "check-paths", path, "--schema", "SETTINGS.json",
                        "--routes", "ANSWERS.json", "--page-csv", "screens.csv",
                    ]),
                }
            from .routing_labels import review_routing_labels

            scope, findings = review_routing_labels(survey, source=survey_path)
            option_scope, option_findings = review_option_order(survey)
            summary = {**data, "routing_label_check": scope, "option_order_check": option_scope, **_survey_summary(survey)}
            summary["commands"] = _WORDING_COMMANDS
            output(summary, warnings=[*findings, *option_findings, *recorded_type_warnings(source), *([mismatch] if mismatch else [])])
        except SystemExit:
            raise
        except Exception as e:
            error(
                "SURVEYS_SHOW_ERROR",
                str(e),
                suggestion="Check the survey path.",
                exit_code=EXIT_ERROR,
            )

    @surveys_group.command("set-scale-direction-randomization", cls=SurveyEditCommand)
    @click.argument("survey_path")
    @click.option(
        "--question",
        "question_names",
        multiple=True,
        help="Linear scale, fixed multiple choice, checkbox groups or matrix columns. Repeat for multiple questions.",
    )
    @click.option("--consistent", is_flag=True, help="Share one direction across the named questions.")
    @click.option(
        "--clear", "clear_policy", is_flag=True, help="Remove scale-direction randomization."
    )
    @click.option(
        "--output",
        "output_path",
        default=None,
        help="Output .ep package or serialized file. Defaults to SURVEY_PATH.",
    )
    def set_scale_direction_randomization(
        survey_path: str,
        question_names: tuple[str, ...],
        consistent: bool,
        clear_policy: bool,
        output_path: str | None,
    ):
        """Present choices, checkbox groups or matrix columns forward or in reverse.

        In Humanize each web response gets its own draw. In model jobs the draw
        is shared across models for each agent, scenario, and iteration.
        """
        try:
            if clear_policy == bool(question_names) or (clear_policy and consistent):
                error(
                    "USAGE_ERROR",
                    "Provide one or more --question options, or use --clear.",
                    exit_code=EXIT_USAGE,
                )
            survey = _load_survey(survey_path, preview=True)
            if clear_policy:
                survey.clear_scale_direction_randomization()
            else:
                survey.randomize_scale_direction(*question_names, consistent=consistent)
            saved = _save_survey_edit(survey, output_path or survey_path)
            if raw_output_written(saved):
                return
            output(_survey_summary(survey, saved=saved))
        except SystemExit:
            raise
        except Exception as e:
            error(
                "SCALE_DIRECTION_RANDOMIZATION_ERROR",
                str(e),
                suggestion="Use existing linear-scale question names and repeat --question for each scale.",
                exit_code=EXIT_ERROR,
            )

    @surveys_group.command("questions")
    @click.argument("survey_path")
    @click.option("--ref", "--commit", help="Read the questions at a local package revision from ep log.")
    @click.option("--question", "names", multiple=True, help="Show the full saved definition of this question. Repeat for several names.")
    @click.option("--full", is_flag=True, help="Show the full saved definitions of all listed questions.")
    def survey_questions(survey_path: str, ref: str | None, names: tuple[str, ...], full: bool):
        """List questions from a Survey or the instrument saved inside Jobs or Results.

        Example:
          ep surveys questions survey.ep
          ep surveys questions survey.ep --question day_passes
          ep surveys questions survey.ep --full
        """
        try:
            source, survey = _read_stored_survey(survey_path, ref=ref)
            mismatch = package_content_warning(source, survey_path, ref=ref)
            requested = set(names)
            unknown = requested.difference(survey.question_names)
            if unknown:
                error(
                    "UNKNOWN_QUESTION",
                    "Unknown survey question(s): " + ", ".join(sorted(unknown)),
                    suggestion="Available questions: " + ", ".join(survey.question_names),
                    exit_code=EXIT_VALIDATION,
                )
            questions = [q for q in survey.questions if not requested or q.question_name in requested]
            guidance = {}
            if ref is None and source is survey and Path(survey_path).is_file():
                guidance = menu_contract_guidance(survey_path, questions)

            commands = dict(_WORDING_COMMANDS)
            if source is survey and ref is None and Path(survey_path).is_file():
                from shlex import join

                commands["review_web_pages_and_assistant"] = join([
                    "ep", "humanize", "schema", "validate", "--survey", survey_path, "--schema", "SETTINGS.json",
                ])
            settings = {}
            if len(questions) == 1:
                question = questions[0]
                commands["question_schema"] = f"ep schema show --question-type {question.question_type}"
                fields = question_constructor_parameters(type(question))
                settings["optional_parameters"] = [name for name, field in fields.items() if not field["required"]]
            output(
                {
                    "object_type": "Survey",
                    "commands": commands,
                    **settings,
                    **(_routing_check_hint(survey, survey_path) if source is survey and ref is None and Path(survey_path).is_file() else {}),
                    "source_object_type": type(source).__name__,
                    **({"commit": source.git.commit} if ref is not None else {}),
                    **guidance,
                    "question_count": len(questions),
                    "questions": [
                        q.to_dict(add_edsl_version=False) if full or names else _question_summary(q)
                        for q in questions
                    ],
                },
                warnings=[*([mismatch] if mismatch else []), *recorded_type_warnings(source, names)],
            )
        except SystemExit:
            raise
        except Exception as e:
            error(
                "SURVEYS_QUESTIONS_ERROR",
                str(e),
                suggestion="Check the survey path.",
                exit_code=EXIT_ERROR,
            )

    @surveys_group.command("add-skip-rule", cls=SurveyEditCommand)
    @click.argument("survey_path")
    @click.option("--question", "question_name", required=True, help="Question to skip before it is shown. The expression can use earlier answers.")
    @click.option("--expression", required=True, help="Expression that triggers the rule.")
    @click.option("--next", "next_question", default=None, help="Destination question name or index. Defaults to the next question.")
    @click.option("--output", "-o", "output_path", default=None, help="Output .ep package, serialized file, or '-' for raw JSON stdout. Defaults to SURVEY_PATH.")
    @click.option("--prior-answer", "prior_answers", multiple=True,
                  help="Treat a guarded answer as missing if its block comes later. Repeat for each name.")
    def add_skip_rule(survey_path: str, question_name: str, expression: str, next_question: str | None,
                      output_path: str | None, prior_answers: tuple[str, ...]):
        """Add a pre-question skip rule.

        Example:
          ep surveys add-skip-rule survey.ep --question q1 --expression "{{ q0.answer }} == 'no'"

        To end the interview after an answer (including a Qualtrics ENDOFSURVEY
        destination), use add-stop-rule on the question that receives that answer.
        Replay both branches with surveys check-paths --routes.

        When several destination rules match the same question, the last added wins.
        If no skip condition matches, the respondent answers this question and then
        follows its normal routing. To make two follow-ups alternatives, check
        the full path for each group with ep surveys check-paths.
        """
        try:
            survey = _load_survey(survey_path, preview=True)
            if next_question is None:
                survey = survey.add_skip_rule(question_name, expression, prior_answers=prior_answers)
            elif prior_answers:
                raise ValueError("--prior-answer applies only to a skip without --next.")
            else:
                survey = survey.add_rule(
                    question_name,
                    expression,
                    _parse_next_question(next_question),
                    before_rule=True,
                )
            saved = _save_survey_edit(survey, output_path or survey_path)
            if raw_output_written(saved):
                return
            # The saved rule also contains the normalized form of a legacy expression.
            rule = survey.rule_collection[-1]
            warnings = []
            if re.search(r"\{\{\s*" + re.escape(question_name) + r"\s*\.\s*answer\b", rule.expression):
                warnings.append({
                    "code": "SKIP_USES_CURRENT_ANSWER",
                    "message": f"The skip rule runs before {question_name} has an answer.",
                    "suggestion": "To end after this answer, use ep surveys add-stop-rule on this question. "
                                  "To skip a later question, attach the skip rule to that later question. "
                                  "Verify both routes with ep surveys check-paths.",
                })
            output(_survey_summary(survey, saved=saved), warnings=warnings)
        except SystemExit:
            raise
        except Exception as e:
            error(
                "SURVEYS_ADD_SKIP_RULE_ERROR",
                str(e),
                suggestion="Use an existing question as the skip destination. To finish after an answer, "
                           "use ep surveys add-stop-rule on the question being answered.",
                exit_code=EXIT_ERROR,
            )

    @surveys_group.command("add-stop-rule", cls=SurveyEditCommand)
    @click.argument("survey_path")
    @click.option("--question", "question_name", required=True, help="Question name where the rule is evaluated.")
    @click.option("--expression", required=True, help="Expression that ends the survey when true.")
    @click.option("--output", "-o", "output_path", default=None, help="Output .ep package, serialized file, or '-' for raw JSON stdout. Defaults to SURVEY_PATH.")
    def add_stop_rule(survey_path: str, question_name: str, expression: str, output_path: str | None):
        """Add a post-answer stop rule.

        Example:
          ep surveys add-stop-rule survey.ep --question q0 --expression "{{ q0.answer }} == 'no'"
        """
        try:
            survey = _load_survey(survey_path, preview=True)
            survey = survey.add_stop_rule(question_name, expression)
            saved = _save_survey_edit(survey, output_path or survey_path)
            if raw_output_written(saved):
                return
            output(_survey_summary(survey, saved=saved))
        except SystemExit:
            raise
        except Exception as e:
            error(
                "SURVEYS_ADD_STOP_RULE_ERROR",
                str(e),
                suggestion="Check the survey path, question name, and expression.",
                exit_code=EXIT_ERROR,
            )

    @surveys_group.command("drop-question", cls=SurveyEditCommand)
    @click.argument("survey_path")
    @click.option("--question", "question_name", required=True, help="Question name to remove.")
    @click.option("--output", "-o", "output_path", default=None, help="Output .ep package, serialized file, or '-' for raw JSON stdout. Defaults to SURVEY_PATH.")
    def drop_question(survey_path: str, question_name: str, output_path: str | None):
        """Remove one question and update its group and randomization settings.

        Keeps the draw size and removes the question from sampling, order blocks,
        option shuffles and pins. If the remaining pool is too small, the command
        returns a validation error before writing. Use --output to keep the source.

        Example:
          ep surveys drop-question survey.ep --question q1 --output revised.ep
        """
        from edsl.surveys.exceptions import SurveyRoutingDependencyError, SurveySamplingCapacityError

        try:
            survey = _load_survey(survey_path, preview=True)
            survey = survey.delete_question(question_name)
            saved = _save_survey_edit(survey, output_path or survey_path)
            if raw_output_written(saved):
                return
            output(_survey_summary(survey, saved=saved))
        except SystemExit:
            raise
        except SurveyRoutingDependencyError as exc:
            error(
                "VALIDATION_ERROR", str(exc),
                suggestion="Keep the routing question or revise the affected rules before removing it.",
                exit_code=EXIT_VALIDATION,
                details=[{"question": exc.question_name, "affected_rules": exc.affected_rules}],
            )
        except SurveySamplingCapacityError as exc:
            error(
                "VALIDATION_ERROR", str(exc),
                suggestion="Use ep surveys set-question-sampling --help to revise the draw.",
                exit_code=EXIT_VALIDATION,
                details=[{"question": exc.question_name, "remaining_eligible": exc.remaining,
                          "sample_size": exc.sample_size}],
            )
        except Exception as e:
            error(
                "SURVEYS_DROP_QUESTION_ERROR",
                str(e),
                suggestion="Check the survey path and question name.",
                exit_code=EXIT_ERROR,
            )

    @surveys_group.command("move-question", cls=SurveyEditCommand)
    @click.argument("survey_path")
    @click.option(
        "--question", "question_name", required=True, help="Question name to move."
    )
    @click.option("--index", type=int, help="New zero-based question index.")
    @click.option("--before", help="Place immediately before this question name.")
    @click.option("--after", help="Place immediately after this question name.")
    @click.option(
        "--output",
        "-o",
        "output_path",
        default=None,
        help="Output .ep package, serialized file, or '-' for raw JSON stdout. Defaults to SURVEY_PATH.",
    )
    def move_question(survey_path, question_name, index, before, after, output_path):
        """Move one question, preserving routing, memory, and group membership.

        Example:
          ep surveys move-question survey.ep --question closing --after rating --output revised.ep
        """
        try:
            survey = _load_survey(survey_path, preview=True)
            if sum(value is not None for value in (index, before, after)) != 1:
                error(
                    "USAGE_ERROR",
                    "Choose exactly one of --index, --before or --after.",
                    exit_code=EXIT_USAGE,
                )
            if index is None:
                anchor = before if before is not None else after
                if anchor == question_name or anchor not in survey.question_names:
                    error(
                        "USAGE_ERROR",
                        f"Choose an existing question other than {question_name!r} as the anchor. Got {anchor!r}.",
                        exit_code=EXIT_USAGE,
                    )
                others = [
                    name for name in survey.question_names if name != question_name
                ]
                index = others.index(anchor) + int(after is not None)
            survey = survey.move_question(question_name, index)
            saved = _save_survey_edit(survey, output_path or survey_path)
            if raw_output_written(saved):
                return
            output(_survey_summary(survey, saved=saved))
        except SystemExit:
            raise
        except Exception as e:
            error(
                "SURVEYS_MOVE_QUESTION_ERROR",
                str(e),
                suggestion="Use a zero-based index, keep groups together, and place prerequisites before the questions that use them.",
                exit_code=EXIT_ERROR,
            )


def _build_question_from_fields(
    question_type: str,
    question_name: str,
    question_text: str,
    options: tuple[str, ...],
    json_options: tuple[str, ...] = (),
    question_items: tuple[str, ...] = (),
    answer_keys: tuple[str, ...] = (),
    value_types: tuple[str, ...] = (),
    value_descriptions: tuple[str, ...] = (),
    answer_template: str | None = None,
    option_labels: tuple[str, ...] = (),
    option_sample_size: int | None = None,
    min_value: float | None = None,
    max_value: float | None = None,
    num_selections: int | None = None,
    min_selections: int | None = None,
    max_selections: int | None = None,
    budget_sum: int | None = None,
    min_list_items: int | None = None,
    max_list_items: int | None = None,
    top_k: int | None = None,
    permissive: bool | None = None,
    use_code: bool | None = None,
    include_comment: bool | None = None,
    answering_instructions: str | None = None,
    question_presentation: str | None = None,
    params: tuple[str, ...] = (),
    interview_guide_file: Path | None = None,
    max_turns: int | None = None,
    question_json: str | None = None,
):
    spec = {
        "question_type": question_type,
        "question_name": question_name,
        "question_text": question_text,
    }
    question_options = list(options) + [_parse_json_value(value) for value in json_options]
    if question_options:
        spec["question_options"] = question_options
    if option_sample_size is not None:
        spec["option_sample_size"] = option_sample_size
    _apply_direct_question_flags(
        spec,
        question_items=question_items,
        answer_keys=answer_keys,
        value_types=value_types,
        value_descriptions=value_descriptions,
        answer_template=answer_template,
        option_labels=option_labels,
        min_value=min_value,
        max_value=max_value,
        num_selections=num_selections,
        min_selections=min_selections,
        max_selections=max_selections,
        budget_sum=budget_sum,
        min_list_items=min_list_items,
        max_list_items=max_list_items,
        top_k=top_k,
        permissive=permissive,
        use_code=use_code,
        include_comment=include_comment,
        answering_instructions=answering_instructions,
        question_presentation=question_presentation,
    )
    spec.update(_parse_json_params(params))
    if question_json:
        spec.update(load_json_object(question_json))
    apply_interview_options(spec, spec.get("type") or spec["question_type"], interview_guide_file, max_turns)
    if option_sample_size is not None and (spec.get("type") or spec["question_type"]) not in ("multiple_choice", "checkbox"):
        error("USAGE_ERROR", "--option-sample-size requires a multiple_choice or checkbox question.", exit_code=EXIT_USAGE)
    return _build_question(spec)


def _save_survey_edit(survey, path: str) -> dict:
    return save_edsl_object(survey, path, object_type="Survey", sync_coop=False)


def _output_saved_survey(survey, saved: dict, *, warnings=(), **details) -> None:
    data = {
        "object_type": "Survey",
        "question_count": len(survey.questions),
        "questions": [
            {
                "question_name": q.question_name,
                "question_type": q.question_type,
            }
            for q in survey.questions
        ],
        "saved": saved,
    }
    output({**data, **details}, warnings=[*matrix_row_warnings(survey), *warnings])


def _read_stored_survey(path: str, *, ref=None):
    """Load the read-only source and the questionnaire it actually contains."""
    from shlex import quote
    from edsl import Jobs, Results, Survey

    source = load_any_object(path, preview=True, ref=ref)
    survey = source.survey if isinstance(source, (Jobs, Results)) else source
    if not isinstance(survey, Survey):
        error("UNSUPPORTED_OBJECT", f"No saved survey found in {type(source).__name__}.",
              suggestion=f"Use ep inspect {quote(path)} to review the source object.", exit_code=EXIT_USAGE)
    return source, survey


def _load_survey(path: str, *, preview=False):
    from edsl.surveys import Survey

    survey = load_any_object(path, preview=preview)
    if not isinstance(survey, Survey):
        from edsl.jobs import Jobs
        from shlex import quote

        suggestion = f"Use ep inspect {quote(str(path))} to review this object's contents."
        if isinstance(survey, Jobs):
            error(
                "UNSUPPORTED_OBJECT",
                "This file contains a Jobs object with an embedded survey.",
                suggestion=suggestion + " Use ep jobs preview-prompt to inspect an assigned interview.",
                details=[survey.assignment_summary()], exit_code=EXIT_USAGE,
            )
        error(
            "UNSUPPORTED_OBJECT",
            f"Expected a Survey object, got {type(survey).__name__}.",
            suggestion=suggestion,
            exit_code=EXIT_USAGE,
        )
    return survey


def _completion_quotas(survey):
    """List the saved write anchors for built-in completion counters."""
    from edsl.sharedstate import completion_quota

    counters = {}
    for question, writes in survey._state_before_writes.items():
        for write in writes:
            if write.command != "record":
                continue
            machine = write.definition.machines.get(write.target)
            if machine is None or machine.name != "CompletionQuota":
                continue
            limit = machine.constants.get("limit")
            if type(limit) is not int or limit < 0:
                continue
            if machine.to_dict() != completion_quota(limit).to_dict():
                continue
            key = (write.state_id, write.scope, write.target)
            row = counters.setdefault(key, dict(
                state_id=write.state_id, scope=write.scope, machine=write.target,
                limit=limit, record_questions=[],
            ))
            row["record_questions"].append(question)
    return list(counters.values())


QUOTA_GUIDE = "ep skills show edsl-shared-state --reference references/completion-quotas.md"


def _balanced_allocations(survey):
    """Describe built-in reservations without exposing seeds or participant data."""
    from edsl.sharedstate import balanced_allocator
    from edsl.sharedstate.model import ScopeKey, step_to_dict
    from edsl.sharedstate.refs import AnswerRef

    scopes = {}
    for question, writes in survey._state_before_writes.items():
        for write in writes:
            if write.command != "allocate":
                continue
            machine = write.definition.machines.get(write.target)
            if machine is None or machine.name != "BalancedAllocator":
                continue
            # A custom machine may use the same command and name.
            config = machine.constants
            eligible = "eligible" in write.inputs
            if not config.get("seed"):
                continue
            try:
                expected = balanced_allocator(**config, with_eligibility=eligible)
            except (TypeError, ValueError):
                continue
            if expected.to_dict() != machine.to_dict():
                continue
            # Compare configured scope expressions without printing their values.
            # Runtime references can resolve to the same scope for some interviews.
            scope = ScopeKey(step_to_dict(write)["scope"]).canonical
            step = {
                "question": question,
                "scope_group": scopes.setdefault(scope, len(scopes) + 1),
                "machine": write.target,
                "state_id": write.state_id,
                "alternatives": config["alternatives"],
                "sample_size": config.get("sample_size", 1),
                "with_eligibility": eligible,
            }
            if config.get("allow_shortfall"):
                step["allow_shortfall"] = True
            pool = write.inputs.get("eligible")
            if isinstance(pool, AnswerRef):
                step["eligible_question"] = pool.question_name
            if "rounds" in config:
                round_id = write.inputs.get("round_id")
                if isinstance(round_id, str):
                    step["round_id"] = round_id
                    step["uniform"] = round_id in config["uniform_rounds"]
            yield step


def _has_cross_block_ratings(survey):
    """Suggest an example when a later skip reads ratings from every shuffled block."""
    order = survey.question_order
    indices = survey.question_name_to_index
    numeric = {i for i, q in enumerate(survey.questions) if q.question_type == "numerical"}
    if len(numeric) < 2:
        return False
    blocks = {b["name"]: {indices[q] for q in b["questions"]} for b in order["blocks"]}
    for draw in order["block_order"]:
        if draw.get("sample_size") or len(draw["blocks"]) < 2:
            continue
        members = [blocks[name] for name in draw["blocks"]]
        last = max(set.union(*members), default=-1)
        for rule in _non_default_rules(survey):
            if rule.before_rule and rule.current_q > last:
                sources = numeric.intersection(rule.named_questions_by_index)
                if all(sources & block for block in members):
                    return True
    return False


def _has_block_follow_up(survey, allocations):
    """Find a skip based on an earlier answer in the same moving block."""
    order = survey.question_order
    moving = {name for draw in order["block_order"] for name in draw["blocks"]}
    scopes = [
        set(block["questions"])
        for block in order["blocks"]
        if block["name"] in moving and len(block["questions"]) > 1
    ]
    # A nested reservation also guards downstream questions in its block.
    # Point those rules to the allocation guides instead.
    reservations = {a["question"] for a in allocations or ()}
    names = survey.question_names
    for rule in _non_default_rules(survey):
        if not rule.before_rule or rule.current_q not in range(len(names)):
            continue
        sources = {
            names[i] for i in rule.named_questions_by_index if 0 <= i < rule.current_q
        } - reservations
        if any(names[rule.current_q] in scope and sources & scope for scope in scopes):
            return True
    return False


def _answer_piping_guidance(survey):
    """Offer examples for structured filters and direct option piping."""
    import re
    structured = re.compile(
        r"\{\{(?:(?!\}\}).)*?\|\s*(?:matrix_rows_for|matrix_row_options|table_entry|matrix_answer|first_ranked_choice|"
        r"single_ranked_choice|ranked_selection|selected_choices?|write_in_text|answer_sum|answer_scale)\b", re.S,
    )
    questions = [
        q.question_name for q in survey.questions
        if any(
            isinstance(text, str) and structured.search(text)
            for text in (q.question_text, *(getattr(q, "item_labels", None) or {}).values())
        ) or (
            q.question_type in ("rank", "checkbox", "multiple_choice")
            and isinstance(q.question_options, str)
            and (
                re.fullmatch(r"\{\{\s*(?:\w+\.answer|\[\s*\w+\.answer\s*\])\s*\}\}", q.question_options)
                or structured.search(q.question_options)
                or re.search(r"""\.answer\s*\|\s*map\(['"]selected_choice['"],""", q.question_options)
            )
        )
    ]
    guidance = {}
    if questions:
        guidance["answer_piping_questions"] = questions
        guidance["answer_piping_guide"] = "ep skills show edsl-surveys --reference references/answer-piping.md"
    budgets = [
        q.question_name for q in survey.questions
        if q.question_type == "budget" and getattr(q, "option_labels", None)
    ]
    clicks = [
        dict(question=q.question_name, min_clicks=q.min_clicks, max_clicks=q.max_clicks,
             required_region_groups=q.required_region_groups)
        for q in survey.questions if q.question_type == "image_click"
    ]
    drawings = [q.question_name for q in survey.questions if q.question_type == "drawing"]
    if drawings:
        guidance["drawing_questions"] = drawings
        guidance["drawing_guide"] = "ep skills show edsl-surveys --reference references/drawing.md"
    if clicks:
        guidance["image_click_questions"] = clicks
        guidance["image_click_guide"] = "ep skills show edsl-surveys --reference references/image-regions.md"
    if budgets:
        guidance["labelled_budgets"] = budgets
        guidance["budget_label_guide"] = "ep skills show edsl-surveys --reference references/budget-labels.md"
    return guidance


def _has_randomized_ending(survey, allocations):
    """Find a stop marker inside a moving block or guarded by a draw."""
    from edsl.surveys import EndOfSurvey

    markers = {
        i for i, q in enumerate(survey.questions)
        if q.question_type == "compute" and q.question_text == "end"
    }
    if not markers:
        return False
    rules = _non_default_rules(survey)
    stops = markers & {
        r.current_q for r in rules if not r.before_rule and r.next_q == EndOfSurvey
    }
    names = survey.question_names
    moving = {b for order in survey.question_order.get("block_order", ()) for b in order["blocks"]}
    if any(names[i] in block["questions"] for block in survey.question_order.get("blocks", ())
           if block["name"] in moving for i in stops):
        return True
    draws = {a["question"] for a in allocations or ()}
    draws.update(q.question_name for q in survey.questions if q.question_type == "random")
    return any(
        names[i] in draws for rule in rules if rule.before_rule and rule.current_q in stops
        for i in rule.named_questions_by_index if 0 <= i < rule.current_q
    )


def _balanced_child_guides(survey, allocations):
    """Suggest recipes for nested block orders guarded by a reservation."""
    from edsl.surveys.block_order import OrderLayout

    order = survey.question_order
    draws = order.get("block_order", ())
    if len(draws) < 2:
        return []
    names = survey.question_names
    parents = OrderLayout(order, names).nested_orders()
    blocks = {block["name"]: block["questions"] for block in order["blocks"]}
    guarded = {}
    reservations = {a["question"] for a in allocations}
    for rule in _non_default_rules(survey):
        if rule.before_rule and rule.current_q in range(len(names)):
            for i in rule.named_questions_by_index:
                if 0 <= i < rule.current_q and names[i] in reservations:
                    guarded.setdefault(names[i], set()).add(names[rule.current_q])
    guides = []
    for draw in draws:
        if draw["name"] not in parents:
            continue
        members = {q for block in draw["blocks"] for q in blocks[block]}
        # A reservation inside the enclosing block chooses the child
        # sample. Only an earlier reservation can choose the parent.
        parent = blocks[parents[draw["name"]]["parent_block"]]
        guards = {name for name, targets in guarded.items() if targets & members}
        if not any(members <= guarded[name] for name in guards.difference(parent)):
            continue
        if draw.get("sample_size") and draw["sample_size"] < len(draw["blocks"]):
            recipe = "mixed-nested-draws"
        elif not draw.get("allowed_orders") and len(guards) == 1 and not members & reservations:
            # A second allocator can select only some of the children
            # even when their order itself is a full permutation.
            recipe = "balanced-section-shuffles"
        else:
            continue
        command = _guide_command(recipe)
        if command not in guides:
            guides.append(command)
    return guides


def _balanced_question_sample(survey, allocations):
    """A reservation controls every member of a fully permuted bank."""
    guards = {}
    for rule in _non_default_rules(survey):
        if rule.before_rule:
            for index in rule.named_questions_by_index:
                if 0 <= index < rule.current_q:
                    guards.setdefault(survey.question_names[index], set()).add(
                        survey.question_names[rule.current_q]
                    )
    for draw in allocations:
        pool = draw.get("alternatives") or ()
        if not 1 < draw.get("sample_size", 1) < len(pool):
            continue
        guarded = guards.get(draw["question"], set())
        if any(
            block["method"] == "permute" and len(block["questions"]) == len(pool)
            and guarded.issuperset(block["questions"])
            for block in survey.question_order["blocks"]
        ):
            return True
    return False


def _independent_sample_order(survey, allocations):
    """Look for a full shuffle of separate reservations and their computed flags."""
    samples = {
        a["question"]: a["state_id"] for a in allocations
        if (a.get("sample_size") or 0) > 1
    }
    if len(samples) < 2:
        return False
    blocks = {b["name"]: b["questions"] for b in survey.question_order["blocks"]}
    computed = {q.question_name for q in survey.questions if q.question_type == "compute"}
    for order in survey.question_order.get("block_order", ()):
        groups = [blocks[b] for b in order["blocks"]]
        if order.get("allowed_orders") or order.get("sample_size") not in (None, len(groups)):
            continue
        if len(groups) >= 2 and all(
            len(group) > 1 and group[0] in samples and computed.issuperset(group)
            and not samples.keys() & set(group[1:]) for group in groups
        ) and len({samples[group[0]] for group in groups}) == len(groups):
            return True
    return False


def _has_conditional_arm_shuffle(survey, allocations, layout, parents, full):
    """Recognize both nested block orders and an assignment gating a shuffle."""
    names = survey.question_names
    assignments = {q.question_name for q in survey.questions if q.question_type == "random"}
    assignments.update(a["question"] for a in allocations if (a.get("sample_size") or 1) == 1)
    single = {o["name"] for o in layout.orders if o.get("sample_size") == 1}
    if not assignments and not single:
        return False
    guards = {}
    for rule in _non_default_rules(survey):
        if rule.before_rule and rule.current_q in range(len(names)):
            guards.setdefault(names[rule.current_q], set()).update(
                names[i] for i in rule.named_questions_by_index if 0 <= i < rule.current_q
            )
    for child in full:
        members = layout.block_by_question[child]
        # At least one page also depends on an earlier screener.
        if not any(guards.get(q, set()) - assignments - members.keys() for q in members):
            continue
        if parents.get(child, {}).get("parent_order") in single:
            return True
        # An imported QSF can use a random question or shared allocation
        # instead of an explicit parent block order. It must gate every page.
        common = assignments.difference(members)
        for q in members:
            common.intersection_update(guards.get(q, ()))
        if common:
            return True
    return False


def _quota_draw_guide(survey, allocations):
    """Distinguish eligibility before reservation from rerouting after it."""
    pools = {a.get("eligible_question") for a in allocations}
    sources = {
        name for name, reads in survey._state_reads.items()
        if name not in survey._state_before_writes
        and any(getattr(r.definition.machines.get(r.target), "name", None) == "CompletionQuota"
                for r in reads)
    }
    if not sources:
        return None
    guards = {}
    for rule in _non_default_rules(survey):
        if rule.before_rule:
            guards.setdefault(rule.current_q, set()).update(
                survey.question_names[i] for i in rule.named_questions_by_index
                if 0 <= i < rule.current_q
            )
    draws = {a["question"] for a in allocations}
    records = {name for quota in _completion_quotas(survey) for name in quota["record_questions"]}
    assigned, later_reads, destinations = set(), set(), set()
    for i, q in enumerate(survey.questions):
        if q.question_type != "compute":
            continue
        name = q.question_name
        deps = {ref[0] for ref in q.extract_parameters(q.question_text) if ref} | guards.get(i, set())
        if (assigned and name in sources) or deps & later_reads:
            later_reads.add(name)
        if deps & sources:
            if name in pools:
                return "quota-filtered-draws"
            sources.add(name)
        if name in records and deps & destinations:
            return "quota-fallback"
        if name in draws or deps & assigned:
            assigned.add(name)
        if name in assigned and name in later_reads and name not in records:
            destinations.add(name)
    return None


def _has_stratified_image(survey, draws):
    """Find an image indexed by a computation combining guarded draws."""
    import re

    sources = {(name, "answer"): {name} for name in draws}
    for question in survey.questions:
        text = question.question_text
        if question.question_name in draws or "{{" not in text:
            continue
        if question.question_type == "compute":
            refs = question.extract_parameters(text)
            sources[(question.question_name, "answer")] = set().union(
                *(sources[ref] for ref in refs if ref in sources)
            )
        else:
            for image in re.findall(r"!\[.*?\]\((\{\{[^{}]+\}\})\)", text):
                refs = question.extract_parameters(image)
                if any(len(sources.get(ref, ())) > 1 for ref in refs):
                    return True
    return False


def _has_treatment_scale(survey, assignment):
    """Trace the saved arm through computed fields to a matrix column."""
    sources = {(assignment, "answer")}
    for q in survey.questions:
        if q.question_type == "compute" and "{{" in q.question_text:
            if sources.intersection(q.extract_parameters(q.question_text)):
                sources.add((q.question_name, "answer"))
        elif q.question_type == "matrix":
            for label in q.question_options:
                if isinstance(label, str) and "{{" in label and sources.intersection(q.extract_parameters(label)):
                    return True
    return False


def _has_skip_before_shuffle(survey, orders):
    """Find a common guard on the last two questions before a block draw."""
    starts = {b["name"]: b["questions"][0] for b in survey.question_order["blocks"]}
    guards = {}
    for rule in _non_default_rules(survey):
        # A shared allocation or integer threshold can gate an entire
        # preceding arm. Look for an exit based on a respondent action.
        if rule.before_rule and any(
            survey.questions[i].question_type not in ("compute", "random")
            for i in rule.named_questions_by_index if 0 <= i < rule.current_q
        ):
            guards.setdefault(rule.current_q, set()).add(rule.expression)
    indices = survey.question_name_to_index
    for order in orders:
        start = min(indices[starts[name]] for name in order["blocks"])
        if guards.get(start - 1, set()) & guards.get(start - 2, set()):
            return True
    return False


def _has_sampled_threshold(survey, allocations):
    """Look for an ordered comparison between a draw and a numerical response."""
    draws = {a["question"] for a in allocations}
    draws.update(q.question_name for q in survey.questions if q.question_type == "random")
    if not draws:
        return False
    sources = {name: {"draw"} for name in draws}
    for q in survey.questions:
        if q.question_type == "numerical":
            sources[q.question_name] = {"answer"}
        elif q.question_type == "compute" and q.question_name not in draws:
            refs = q.extract_parameters(q.question_text)
            sources[q.question_name] = set().union(*(
                sources.get(ref[0], set()) for ref in refs if ref and ref[-1] == "answer"
            ))
    for rule in _non_default_rules(survey):
        if not rule.before_rule or not any(op in rule.expression for op in ("<", ">")):
            continue
        controls = [
            sources.get(survey.question_names[i]) for i in rule.named_questions_by_index
            if 0 <= i < rule.current_q
        ]
        if {"answer"} in controls and {"draw"} in controls:
            return True
    return False


def _has_integer_route(survey):
    """Find a rule on an integer computed from a saved random draw."""
    draws = {q.question_name for q in survey.questions if q.question_type == "random"}
    if not draws:
        return False
    controls = {
        index for rule in _non_default_rules(survey) if rule.before_rule
        for index in rule.named_questions_by_index
    }
    for i in controls:
        q = survey.questions[i]
        if q.question_type == "compute" and "| int" in q.question_text:
            refs = q.extract_parameters(q.question_text)
            if any((draw, "answer") in refs for draw in draws):
                return True
    return False


def _has_visit_pipe(survey, orders):
    """Look for an earlier text input in the same shuffled block on another page."""
    moving = {name for order in orders for name in order["blocks"]}
    pages = {
        survey.question_names[i]: page
        for page, (start, end) in survey.question_groups.items()
        for i in range(start, end + 1)
    }
    for block in survey.question_order["blocks"]:
        if block["name"] not in moving:
            continue
        submitted = {}
        for name in block["questions"]:
            if name not in pages:
                continue
            question = survey[name]
            if submitted and "verbatim" in question.question_text:
                refs = question.extract_parameters(question.question_text)
                if any(page != pages[name] and (source, "answer") in refs
                       for source, page in submitted.items()):
                    return True
            if question.question_type == "free_text":
                submitted[name] = pages[name]
    return False


def _randomization_guides(survey, allocations, *, field_shuffles=()):
    """Return runnable help commands for the design features we can identify."""
    guides = []
    slot_names = {
        name for pool in survey.question_order["blocks"] if pool.get("fixed_page_slots")
        for name in pool["questions"]
    }
    if any(
        q.question_name in slot_names and q.question_type == "survey_message"
        and not q.question_text and any(
            rule.current_q == index and rule.before_rule and rule.expression == "True"
            for rule in _non_default_rules(survey)
        )
        for index, q in enumerate(survey.questions)
    ):
        guides.append(_guide_command("shuffled-timer-slots"))
    # A skip before the uniform draw screens the entire lottery. A page
    # skipped after assignment can only affect that page.
    screened = {
        rule.current_q for rule in _non_default_rules(survey)
        if rule.before_rule and rule.current_q in range(len(survey.questions))
        and survey.questions[rule.current_q].question_type == "random"
    }
    if screened and any(
        rule.before_rule and screened.intersection(rule.named_questions_by_index)
        for rule in _non_default_rules(survey)
    ):
        guides.append(_guide_command("screened-draws"))
    messages = {i for i, q in enumerate(survey.questions) if q.question_type == "survey_message"}
    if len(messages) >= 2 and any(
        rule.before_rule and "continued" in rule.expression
        and len(messages.intersection(rule.named_questions_by_index)) >= 2
        for rule in _non_default_rules(survey)
    ):
        guides.append(_guide_command("message-exposure"))
    if _has_randomized_ending(survey, allocations):
        guides.append(_guide_command("randomized-endings"))
    shuffled = set(survey.questions_to_randomize or ())
    if any(q.question_name in shuffled and q.question_type == "budget" for q in survey.questions):
        guides.append(_guide_command("shuffled-budgets"))
    if shuffled and any(
        q.question_name in shuffled
        and q.question_type == "multiple_choice"
        and getattr(q, "option_labels", None)
        for q in survey.questions
    ):
        guides.append(_guide_command("shuffled-choice-labels"))
    if any(getattr(q, "option_sample_size", None) is not None for q in survey.questions):
        guides.append(_guide_command("sampled-options"))
    if survey.question_order.get("block_order"):
        orders = survey.question_order["block_order"]
        # In a response-dependent Loop & Merge sample the order contains
        # every candidate. A separate computation limits the eligible IDs.
        if any(
            q.question_type == "compute"
            and "run.block_positions" in q.question_text
            and ".answer" in q.question_text
            and "|select|sort|map(attribute=1)|list)[:" in "".join(q.question_text.split())
            for q in survey.questions
        ):
            guides.append(_guide_command("eligible-loop-sample"))
        if any(
            q.question_type == "compute"
            and q.question_text.count("run.block_positions") >= 2
            and (" < " in q.question_text or " > " in q.question_text)
            for q in survey.questions
        ):
            guides.append(_guide_command("between-blocks"))
        if any(
            q.question_type == "compute" and "run.block_positions" in q.question_text
            and ("|min|last" in "".join(q.question_text.split())
                 or q.question_name.startswith("qsf_eligible_position"))
            for q in survey.questions
        ):
            guides.append(_guide_command("first-eligible-section"))
        if any(
            q.question_type == "compute" and "run.block_positions" in q.question_text
            and "| max | last" in q.question_text
            for q in survey.questions
        ):
            guides.append(_guide_command("last-eligible-page"))
        from edsl.surveys.block_order import OrderLayout

        layout = OrderLayout(survey.question_order, survey.question_names)
        parents = layout.nested_orders()
        full = {
            order["name"] for order in orders
            if not order.get("allowed_orders")
            and order.get("sample_size") in (None, len(order["blocks"]))
        }
        if _has_skip_before_shuffle(survey, orders):
            guides.append(_guide_command("shuffle-exits"))
        if _has_integer_route(survey):
            guides.append(_guide_command("integer-routes"))
        if survey.question_groups and _has_visit_pipe(survey, orders):
            guides.append(_guide_command("visit-pipes"))
        if full and _has_conditional_arm_shuffle(survey, allocations or (), layout, parents, full):
            guides.append(_guide_command("conditional-arm-shuffles"))
        # A page moves with its section while a smaller pool inside
        # that page leaves the closing prompt in place.
        groups = survey.question_order["blocks"]
        moving_names = {name for order in orders if order["name"] in full for name in order["blocks"]}
        if any(
            section["name"] in moving_names and pool.get("fixed_page_slots")
            and set(pool["questions"]) <= set(section["questions"][:-1])
            for section in groups for pool in groups
        ):
            guides.append(_guide_command("fixed-section-endings"))
        if parents and not allocations and len(full) == len(orders):
            guides.append(_guide_command("nested-shuffles"))
        guides.append(_guide_command("nested-randomizers"))
        moving = {block for order in survey.question_order["block_order"] for block in order["blocks"]}
        if any(
            getattr(read.definition.machines.get(read.target), "name", None) == "CompletionQuota"
            for block in survey.question_order["blocks"] if block["name"] in moving
            for name in block["questions"]
            for read in survey._state_reads.get(name, ())
            if name not in survey._state_before_writes
        ):
            guides.append(_guide_command("moving-quotas"))
        if _has_cross_block_ratings(survey):
            guides.append(_guide_command("all-loop-ratings"))
        if _has_block_follow_up(survey, allocations):
            guides.append(_guide_command("shuffled-follow-ups"))
            # A package stores groups and skip rules. The live form
            # settings are separate, so suggest a recipe without inferring
            # that it was deployed with group presentation.
            if survey.question_groups:
                guides.append(_guide_command("live-loop-rows"))
    if any(b.get("fixed_page_slots") for b in survey.question_order["blocks"]):
        guides.append(_guide_command("page-slots"))
    if any("follow_order_of" in b for b in survey.question_order["blocks"]):
        guides.append(_guide_command("matched-rows"))
    # The Humanize file is separate. Suggest the recipe only for a
    # within-page permutation of multiple numerical answers.
    numerical = {q.question_name for q in survey.questions if q.question_type == "numerical"}
    if any(
        block.get("fixed_page_slots") and len(block["questions"]) > 1
        and numerical.issuperset(block["questions"])
        for block in survey.question_order["blocks"]
    ):
        guides.append(_guide_command("numeric-rows"))
    if any(getattr(q, "option_content", None) for q in survey.questions):
        guides.append(_guide_command("picture-options"))
    if any(q.question_type == "group_rank" and q.choice_images for q in survey.questions):
        guides.append(_guide_command("image-cards"))
    if any(q.question_type == "group_rank" for q in survey.questions):
        guides.append(_guide_command("group-rank"))
    if any(getattr(q, "randomize_items", False) or getattr(q, "item_content", None) for q in survey.questions):
        guides.append(_guide_command("matrix-rows"))
    choice_names = {
        q.question_name for q in survey.questions
        if q.question_type in ("checkbox", "multiple_choice", "matrix", "checkbox_matrix")
    }
    if any(
        q.question_type in ("matrix", "checkbox_matrix") and q.column_labels and isinstance(q.question_options, str)
        for q in survey.questions
    ):
        guides.append(_guide_command("conditional-matrix-rows"))
    for grid in survey.questions:
        if grid.question_type != "matrix" or not isinstance(grid.question_items, str) or not grid.item_labels:
            continue
        references = grid.extract_parameters(grid.question_items)
        selected = any((name, "answer") in references for name in choice_names)
        command = _guide_command("selected-matrix-rows" if selected else "conditional-matrix-rows")
        if command not in guides:
            guides.append(command)
    if field_shuffles:
        guides.append(_guide_command("field-shuffles"))
    if allocations:
        # QSF reports can omit the sample size. Read it from the allocator
        # so that import and inspection give the same recommendation.
        single = allocations[0] if len(allocations) == 1 else {}
        if single and "sample_size" not in single:
            single = next(_balanced_allocations(survey), {})
        if (single.get("sample_size") == 1 and "round_id" not in single
                and not single.get("with_eligibility") and not single.get("eligible_question")):
            if single.get("question") and _has_treatment_scale(survey, single["question"]):
                guides.append(_guide_command("treatment-scales"))
            guides.append(_guide_command("balanced-arms"))
        elif _independent_sample_order(survey, allocations):
            guides.insert(0, _guide_command("independent-samples"))
        else:
            guides.append(_guide_command("balanced-randomizers"))
        guides.extend(_balanced_child_guides(survey, allocations))
        if any(a.get("with_eligibility") or a.get("eligible_question") for a in allocations):
            guides.append(_guide_command("eligible-randomizers"))
            if any(a.get("allow_shortfall") for a in allocations):
                guides.insert(0, _guide_command("eligible-block-samples"))
        if _balanced_question_sample(survey, allocations):
            guides.insert(0, _guide_command("balanced-question-samples"))
        if quota_guide := _quota_draw_guide(survey, allocations):
            guides.insert(0, _guide_command(quota_guide))
        round_pools = {
            (a["state_id"], a["machine"], a.get("scope_group"))
            for a in allocations if "round_id" in a
        }
        if len(round_pools) > 1:
            guides.insert(0, _guide_command("interleaved-rounds"))
        if round_pools:
            guides.append(_guide_command("distinct-rounds"))
        # Separate guarded draws can balance within strata. The predicates
        # need not be mutually exclusive, so suggest a guide without labeling the design.
        guarded = {
            survey.question_names[rule.current_q]
            for rule in _non_default_rules(survey)
            if rule.before_rule and rule.current_q in range(len(survey.question_names))
        }
        counters, filtered = set(), set()
        for draw in allocations:
            if draw["question"] not in guarded:
                continue
            # QSF imports share the requested allocation scope. Saved surveys
            # can use multiple scopes of the same named machine.
            key = (draw["state_id"], draw["machine"], draw.get("scope_group"))
            counters.add(key)
            if draw.get("with_eligibility") or draw.get("eligible_question"):
                filtered.add(key)
        if len(counters) > 1:
            guides.append(_guide_command("stratified-randomizers"))
            if _has_stratified_image(survey, {a["question"] for a in allocations} & guarded):
                guides.insert(0, _guide_command("stratified-images"))
        if len(filtered) > 1:
            guides.append(_guide_command("eligible-by-group"))
    if _has_sampled_threshold(survey, allocations or ()):
        guides.insert(0, _guide_command("sampled-thresholds"))
    return guides


def _survey_summary(survey, saved: dict | None = None) -> dict:
    from edsl.surveys.revision_diff import sampling_assignment

    rules = _non_default_rules(survey)
    data = {
        "object_type": "Survey",
        "question_count": len(survey.questions),
        "question_names": survey.question_names,
        "questions": [_question_summary(q) for q in survey.questions],
        "item_order": [item.name for item in survey.recombined_questions_and_instructions()],
        "rule_count": len(rules),
        "rules": [_rule_summary(rule, survey.question_names) for rule in rules],
        "question_groups": getattr(survey, "question_groups", {}),
        "questions_to_randomize": getattr(survey, "questions_to_randomize", []),
        "options_to_pin": getattr(survey, "options_to_pin", {}),
        "scale_direction_randomization": getattr(
            survey, "scale_direction_randomization", None
        ),
        "question_sampling": survey.question_sampling,
        "question_order": survey.question_order,
        "memory_plan": _memory_plan_summary(survey),
        "instructions": _instruction_summary(survey),
    }
    if len(survey.question_order.get("block_order") or []) > 1:
        from edsl.surveys.block_order import OrderLayout

        parents = OrderLayout(survey.question_order, survey.question_names).nested_orders()
        if parents:
            data["block_order_parents"] = parents
    if survey._state_before_writes:
        if quotas := _completion_quotas(survey):
            data.update(completion_quotas=quotas, quota_guide=QUOTA_GUIDE)
        allocations = list(_balanced_allocations(survey))
        if allocations:
            data["balanced_allocations"] = allocations
    data.update(_answer_piping_guidance(survey))
    guides = _randomization_guides(survey, data.get("balanced_allocations"))
    if guides:
        data["randomization_guides"] = guides
    if data["scale_direction_randomization"]:
        data["scale_direction_results"] = {
            "model_assignment_unit": "agent_scenario_iteration",
            "human_assignment_unit": "human_response",
            "human_results_example": (
                "ep results select --file responses.ep --column randomization.assignment_id "
                "--column randomization.scale_directions --column randomization.presented_options"
            ),
        }
    if survey.question_sampling:
        data["sampling_assignment_before_routing"] = sampling_assignment(survey.question_sampling)
    if saved is not None:
        data["saved"] = saved
    return data


def _question_summary(question) -> dict:
    from edsl.coop.coop_humanize_schema import _is_background_question

    data = {
        "question_name": question.question_name,
        "question_type": question.question_type,
        "question_text": question.question_text,
    }
    if _is_background_question(question):
        data["humanize_visibility"] = "background"
    if question.question_type == "interview":
        data.update(interview_guide=question.interview_guide, max_turns=question.max_turns)
    if getattr(question, "_is_thinking_question", False):
        from .survey_question_model import model_override

        data["model_override"] = model_override(question)
    if hasattr(question, "question_options"):
        data["question_options"] = getattr(question, "question_options")
    if getattr(question, "option_labels", None):
        data["option_labels"] = question.option_labels
    if getattr(question, "option_sample_size", None) is not None:
        data["option_sample_size"] = question.option_sample_size
    if getattr(question, "option_content", None):
        data["option_content"] = question.option_content
    if question.question_type == "numerical" and question.not_applicable_label:
        data["not_applicable_label"] = question.not_applicable_label
    if question.question_type == "matrix" and question.item_content:
        data["item_content"] = question.item_content
    for attr in ("item_labels", "column_labels", "cell_labels"):
        if getattr(question, attr, None):
            data[attr] = getattr(question, attr)
    if getattr(question, "randomize_items", False):
        data.update(randomize_items=True, items_to_pin=question.items_to_pin)
        if getattr(question, "items_to_reverse", None):
            data.update(
                items_to_reverse=question.items_to_reverse,
                consistent_item_reversal=question.consistent_item_reversal,
            )
    for attr in (
        "min_value", "max_value", "question_items",
        "num_selections", "min_selections", "max_selections",
        "budget_sum", "prices", "answer_keys", "value_types", "permissive",
    ):
        if hasattr(question, attr):
            data[attr] = getattr(question, attr)
    return data


def _rule_summary(rule, question_names) -> dict:
    question = question_names[rule.current_q] if rule.current_q in range(len(question_names)) else None
    target = rule.next_q
    if isinstance(target, int) and 0 <= target < len(question_names):
        next_name = question_names[target]
        effect = f"Skip {question} and continue at {next_name}" if rule.before_rule else f"Continue at {next_name}"
    else:
        effect = f"Skip {question} and end the survey" if rule.before_rule else "End the survey"
    summary = {
        "question": question,
        "when_true": effect,
        "current_q": rule.current_q,
        "expression": rule.expression,
        "next_q": rule.next_q,
        "priority": rule.priority,
        "before_rule": rule.before_rule,
    }
    if rule.block_exit:
        summary["block_exit"] = True
    if rule.prior_answers:
        summary["prior_answers"] = list(rule.prior_answers)
    if rule.before_rule and question is not None:
        fallback = f"Present {question}."
        if rule.current_q + 1 < len(question_names):
            following = question_names[rule.current_q + 1]
            fallback += (
                f" Its ordinary successor in the survey definition is {following}. "
                "After-answer rules, entry rules, and randomization still apply."
            )
        summary["when_no_skip_matches"] = fallback
    return summary


def _non_default_rules(survey) -> list:
    rules = survey.rule_collection.non_default_rules
    return rules() if callable(rules) else rules


def _parse_next_question(value: str):
    try:
        return int(value)
    except ValueError:
        return value


def _parse_json_params(params: tuple[str, ...]) -> dict:
    parsed = {}
    for item in params:
        if "=" not in item:
            error("USAGE_ERROR", f"Invalid --param {item!r}; expected KEY=JSON.", exit_code=EXIT_USAGE)
        key, raw_value = item.split("=", 1)
        key = key.strip()
        if not key:
            error("USAGE_ERROR", f"Invalid --param {item!r}; key is empty.", exit_code=EXIT_USAGE)
        try:
            parsed[key] = json.loads(raw_value)
        except json.JSONDecodeError:
            parsed[key] = raw_value
    return parsed


def _apply_direct_question_flags(
    spec: dict,
    *,
    question_items: tuple[str, ...],
    answer_keys: tuple[str, ...],
    value_types: tuple[str, ...],
    value_descriptions: tuple[str, ...],
    answer_template: str | None,
    option_labels: tuple[str, ...],
    min_value: float | None,
    max_value: float | None,
    num_selections: int | None,
    min_selections: int | None,
    max_selections: int | None,
    budget_sum: int | None,
    min_list_items: int | None,
    max_list_items: int | None,
    top_k: int | None,
    permissive: bool | None,
    use_code: bool | None,
    include_comment: bool | None,
    answering_instructions: str | None,
    question_presentation: str | None,
) -> None:
    if question_items:
        spec["question_items"] = list(question_items)
    if answer_keys:
        spec["answer_keys"] = list(answer_keys)
    if value_types:
        spec["value_types"] = list(value_types)
    if value_descriptions:
        spec["value_descriptions"] = list(value_descriptions)
    if answer_template:
        spec["answer_template"] = load_json_object(answer_template)
    if option_labels:
        spec["option_labels"] = _parse_option_labels(option_labels, spec.get("question_options", []))
    scalar_flags = {
        "min_value": min_value,
        "max_value": max_value,
        "num_selections": num_selections,
        "min_selections": min_selections,
        "max_selections": max_selections,
        "budget_sum": budget_sum,
        "min_list_items": min_list_items,
        "max_list_items": max_list_items,
        "top_k": top_k,
        "permissive": permissive,
        "use_code": use_code,
        "include_comment": include_comment,
    }
    for key, value in scalar_flags.items():
        if value is not None:
            spec[key] = value
    if answering_instructions:
        spec["answering_instructions"] = read_text_or_value(answering_instructions)
    if question_presentation:
        spec["question_presentation"] = read_text_or_value(question_presentation)


def _parse_option_labels(items: tuple[str, ...], question_options: list | None = None) -> dict:
    labels = {}
    for item in items:
        if "=" not in item:
            error("USAGE_ERROR", f"Invalid --option-label {item!r}; expected OPTION=LABEL.", exit_code=EXIT_USAGE)
        raw_key, label = item.split("=", 1)
        if question_options and raw_key in question_options:
            key = raw_key
        else:
            try:
                key = json.loads(raw_key)
            except json.JSONDecodeError:
                key = raw_key
        labels[key] = label
    return labels


def _parse_json_value(value: str):
    try:
        return json.loads(value)
    except json.JSONDecodeError as e:
        error("INVALID_JSON", f"Failed to parse option JSON {value!r}: {e}", exit_code=EXIT_USAGE)


def _parse_pairs(items: tuple[str, ...]) -> dict[str, list[str]]:
    pairs: dict[str, list[str]] = {}
    for item in items:
        if "=" not in item:
            error("USAGE_ERROR", f"Invalid value {item!r}; expected FOCAL=PRIOR.", exit_code=EXIT_USAGE)
        key, value = item.split("=", 1)
        pairs.setdefault(key, []).append(value)
    return pairs


def _save_instruction(survey, path, name):
    saved = _save_survey_edit(survey, path)
    if raw_output_written(saved):
        return
    summary = _survey_summary(survey, saved=saved)
    relevant = survey._relevant_instructions_dict
    summary["instruction_questions"] = [
        q for q in survey.question_names if any(i.name == name for i in relevant[q])
    ]
    output(summary)


def _scoped_instruction(survey, instruction, target_questions):
    """Place a new or revised instruction across the requested question runs."""
    from edsl.instructions import ChangeInstruction

    selected = set(target_questions)
    unknown = selected.difference(survey.question_names)
    if unknown:
        error(
            "VALIDATION_ERROR",
            f"Unknown question(s): {', '.join(sorted(unknown))}.",
            suggestion="Use the names from ep surveys questions.",
            exit_code=EXIT_VALIDATION,
        )

    data = survey.to_dict()
    items = []
    introduced = False
    active = False
    for item in data["questions"]:
        if item.get("edsl_class_name") == "Instruction" and item.get("name") == instruction.name:
            # Keep the original declaration order unless an earlier target needed it first.
            if not introduced:
                items.append(instruction.to_dict())
                introduced = active = True
            continue
        if item.get("edsl_class_name") == "ChangeInstruction" and (
            instruction.name in item["keep"] or instruction.name in item["drop"]
        ):
            item = {**item, "keep": [n for n in item["keep"] if n != instruction.name],
                    "drop": [n for n in item["drop"] if n != instruction.name]}
            if not item["keep"] and not item["drop"]:
                continue
        name = item.get("question_name")
        if name is not None and (name in selected) != active:
            active = name in selected
            if not introduced:
                marker = instruction
                introduced = True
            elif active:
                marker = ChangeInstruction(keep=[instruction.name])
            else:
                marker = ChangeInstruction(drop=[instruction.name])
            items.append(marker.to_dict())
        items.append(item)
    if active:
        items.append(ChangeInstruction(drop=[instruction.name]).to_dict())
    # ChangeInstruction names are assigned in sequence on deserialization.
    # A new marker must not replace an existing named instruction or question.
    marker_count = sum(
        item.get("edsl_class_name") == "ChangeInstruction" for item in items
    )
    named_items = {item.get("question_name") or item.get("name") for item in items}
    conflicts = {f"change_instruction_{i}" for i in range(marker_count)} & named_items
    if conflicts:
        error(
            "VALIDATION_ERROR",
            f"Instruction marker name already in use: {', '.join(sorted(conflicts))}.",
            suggestion="Choose distinct names for questions and instructions.",
            exit_code=EXIT_VALIDATION,
        )
    data["questions"] = items
    return type(survey).from_dict(data)


def _memory_plan_summary(survey) -> dict:
    memory_plan = getattr(survey, "memory_plan", None)
    if memory_plan is None:
        return {}
    try:
        return {
            key: list(getattr(value, "prior_questions", value))
            for key, value in memory_plan.items()
        }
    except Exception:
        return str(memory_plan)


def _wording_rows(survey, warnings):
    from edsl.instructions import ChangeInstruction, Instruction

    for item in survey.recombined_questions_and_instructions():
        if isinstance(item, ChangeInstruction):
            continue
        if isinstance(item, Instruction):
            yield item.name, "", item.text
            continue

        name = item.question_name
        yield name, "", item.question_text
        for field in ("question_items", "question_options"):
            values = getattr(item, field, None)
            shown = "item_labels" if field == "question_items" else "column_labels"
            if isinstance(values, list) and getattr(item, shown, None):
                continue  # Respondents see the labels below, not these keys.
            if isinstance(values, dict) and isinstance(values.get("from"), str):
                warnings.append(f"{name}.{field} is dynamic. Its template and saved additions are included; runtime choices are unavailable.")
                yield name, "", values["from"]
                values = values.get("add", [])
            if isinstance(values, str):
                warnings.append(f"{name}.{field} is dynamic. Its template is included; runtime choices are unavailable.")
                yield name, "", values
            elif isinstance(values, (list, tuple)):
                for value in values:
                    if isinstance(value, str):
                        yield name, "", value
            elif values is not None:
                warnings.append(f"{name}.{field} has structured values. Review the question separately.")
        other = getattr(item, "other_option_text", None)
        saved_options = getattr(item, "question_options", None) or []
        if isinstance(saved_options, dict):
            saved_options = saved_options.get("add", [])
        if other and other not in saved_options:
            yield name, "", other
        labels = getattr(item, "option_labels", None) or {}
        if isinstance(labels, str):
            warnings.append(f"{name}.option_labels is dynamic. Its template is included; runtime labels are unavailable.")
            yield name, "", labels
        elif labels:
            # Saved matrix keys may be strings even when their option codes are numbers.
            options = getattr(item, "question_options", None)
            codes = options if isinstance(options, (list, tuple)) else labels
            for code in codes:
                label = labels.get(code, labels.get(str(code)))
                if label is not None:
                    yield name, code, label
        for field in ("item_labels", "column_labels"):
            for key, label in (getattr(item, field, None) or {}).items():
                yield name, key, label
        for row, cells in (getattr(item, "cell_labels", None) or {}).items():
            for column, label in cells.items():
                if label:
                    yield name, f"{row}, {column}", label


def _instruction_summary(survey) -> list[dict]:
    from edsl.instructions import ChangeInstruction

    return [
        {"name": name, "keep": item.keep, "drop": item.drop}
        if isinstance(item, ChangeInstruction) else {"name": name, "text": item.text}
        for name, item in survey._instruction_names_to_instructions.items()
    ]


def _build_question(spec: dict):
    if not isinstance(spec, dict):
        error("USAGE_ERROR", "Each question spec must be an object.", exit_code=EXIT_USAGE)

    question_type = spec.get("type") or spec.get("question_type")
    question_name = spec.get("name") or spec.get("question_name")
    question_text = spec.get("text") or spec.get("question_text")
    if not question_type or not question_name or not question_text:
        error(
            "USAGE_ERROR",
            "Each question requires type, name, and text fields.",
            exit_code=EXIT_USAGE,
        )

    from edsl.questions.register_questions_meta import RegisterQuestionsMeta
    import edsl.questions  # noqa: F401 - ensures question classes are registered

    type_map = RegisterQuestionsMeta.question_types_to_classes()
    question_cls = type_map.get(question_type)
    if question_cls is None:
        error(
            "UNKNOWN_QUESTION_TYPE",
            f"Unknown question type: {question_type}",
            suggestion="Run ep schema list for every registered type and its purpose. Use ep schema list --search WORD to filter the catalog.",
            exit_code=EXIT_USAGE,
        )

    kwargs = {
        "question_name": question_name,
        "question_text": question_text,
    }
    if "options" in spec:
        kwargs["question_options"] = spec["options"]
    if "question_options" in spec:
        kwargs["question_options"] = spec["question_options"]
    for key, value in spec.items():
        if key in {"type", "question_type", "name", "question_name", "text", "question_text", "options", "question_options"}:
            continue
        kwargs[key] = value
    return question_cls(**kwargs)
