"""Import a QSF draft without losing source mappings or review findings."""

import codecs
from dataclasses import asdict
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import URLError

import click

from edsl.cli_shared import (
    EXIT_ERROR,
    EXIT_NOT_FOUND,
    EXIT_REMOTE,
    EXIT_USAGE,
    EXIT_VALIDATION,
    error,
    output,
    prepare_private_file,
    save_new_edsl_object,
)


@click.command("import-qsf")
@click.argument("source")
@click.option(
    "--output",
    "-o",
    "output_path",
    required=True,
    type=click.Path(path_type=Path, dir_okay=False),
    help="New Survey .ep, .json, or .json.gz file.",
)
@click.option(
    "--report",
    "report_path",
    type=click.Path(path_type=Path, dir_okay=False),
    help="New JSON report file. Defaults to OUTPUT.qsf-report.json.",
)
@click.option(
    "--encoding", default="utf-8", show_default=True, help="Source QSF text encoding."
)
@click.option(
    "--allocation-scope",
    help="Opt into shared-state balanced one-of-N block allocation for this study. Requires stable agent.respondent_id traits; counts reservations, starting at zero.",
)
@click.option(
    "--include-archived-questions",
    is_flag=True,
    help="Include a separate native bank for source questions outside the live flow in the JSON report.",
)
@click.option(
    "--strict",
    is_flag=True,
    help="Save the report but refuse a draft with any review findings.",
)
def import_qsf_command(
    source,
    output_path,
    report_path,
    encoding,
    strict,
    allocation_scope,
    include_archived_questions,
):
    """Convert a local QSF or HTTP(S) QSF URL into a reviewable Survey draft.

    No model calls or Expected Parrot uploads are made. Review the companion
    report before running the survey; unsupported questions may be omitted.
    Existing output files are never replaced.
    """
    from edsl.interop.qsf import import_qsf

    if allocation_scope is not None and not allocation_scope.strip():
        error(
            "USAGE_ERROR", "--allocation-scope must not be blank.", exit_code=EXIT_USAGE
        )

    if output_path.suffix not in {".ep", ".json"} and not output_path.name.endswith(
        ".json.gz"
    ):
        error(
            "USAGE_ERROR",
            "--output requires a .ep, .json, or .json.gz filename.",
            exit_code=EXIT_USAGE,
        )
    report_path = report_path or Path(str(output_path) + ".qsf-report.json")
    if report_path.suffix != ".json":
        error(
            "USAGE_ERROR", "--report requires a .json filename.", exit_code=EXIT_USAGE
        )
    remote = source.startswith(("http://", "https://"))
    paths = [output_path.resolve(), report_path.resolve()]
    if not remote:
        paths.append(Path(source).resolve())
    if len(paths) != len(set(paths)):
        error(
            "USAGE_ERROR",
            "Source, survey output, and report must have different paths.",
            exit_code=EXIT_USAGE,
        )
    for path in (output_path, report_path):
        if path.exists() or path.is_symlink():
            error(
                "USAGE_ERROR",
                f"Output already exists: {path}",
                suggestion="Choose new survey and report filenames.",
                exit_code=EXIT_USAGE,
            )

    try:
        codecs.lookup(encoding)
    except LookupError as exc:
        error(
            "USAGE_ERROR",
            str(exc),
            suggestion="Choose a valid --encoding.",
            exit_code=EXIT_USAGE,
        )
    try:
        report = import_qsf(
            source,
            encoding=encoding,
            allocation_scope=allocation_scope,
            include_archived_questions=include_archived_questions,
        )
    except FileNotFoundError as exc:
        error("FILE_NOT_FOUND", str(exc), exit_code=EXIT_NOT_FOUND)
    except URLError as exc:
        error("REMOTE_ERROR", f"Could not download QSF: {exc}", exit_code=EXIT_REMOTE)
    except json.JSONDecodeError as exc:
        error(
            "INVALID_JSON",
            str(exc),
            suggestion="Provide a Qualtrics QSF JSON export.",
            exit_code=EXIT_USAGE,
        )
    except UnicodeError as exc:
        error(
            "USAGE_ERROR",
            str(exc),
            suggestion="Check --encoding against the QSF export.",
            exit_code=EXIT_USAGE,
        )
    except OSError as exc:
        error("QSF_READ_ERROR", str(exc), exit_code=EXIT_ERROR)
    except Exception as exc:
        error(
            "QSF_IMPORT_ERROR",
            str(exc),
            suggestion="Check the QSF structure and supported importer features.",
            exit_code=EXIT_VALIDATION,
        )

    diagnostic_count = len(report.diagnostics)
    if report.archived_questions is not None:
        diagnostic_count += len(report.archived_questions.diagnostics)
    review_required = bool(diagnostic_count)
    summary = {
        "question_count": len(report.survey.questions),
        "diagnostic_count": diagnostic_count,
        "requires_review": review_required,
        "allocations": [
            a
            for a in report.assignments
            if a.get("kind")
            in {"balanced_allocation", "balanced_subset_writes", "balanced_page_sample"}
        ],
        "report": {"path": str(report_path), "format": "json"},
    }
    if report.scenario_list is not None:
        summary["scenario_attachment"] = {
            "rows": len(report.scenario_list),
            "method": report.scenario_list_method,
            "source": "scenario_list in the import report",
        }
    document = {
        "format": "edsl-qsf-import-report-v1",
        "source": report.source.to_dict(),
        "survey": report.survey.to_dict(),
        "humanize_schema": report.humanize_schema,
        "page_timers": report.page_timers,
        "flow_endings": report.flow_endings,
        "browser_metadata": report.browser_metadata,
        "questions": report.questions,
        "side_by_side": report.side_by_side,
        "diagnostics": [asdict(item) for item in report.diagnostics],
        "rankings": {name: asdict(item) for name, item in report.rankings.items()},
        "checkboxes": {name: asdict(item) for name, item in report.checkboxes.items()},
        "assignments": report.assignments,
        "skips": report.skips,
        "requires_review": review_required,
    }
    if report.archived_questions is not None:
        archive = report.archived_questions
        document["archived_questions"] = {
            "survey": archive.survey.to_dict(),
            "timer_templates": archive.timer_templates,
            "metadata_templates": archive.metadata_templates,
            **{
                field: {
                    block_id: {
                        "survey": block.survey.to_dict(),
                        "humanize_schema": block.humanize_schema,
                        "questions": block.questions,
                        "side_by_side": block.side_by_side,
                        "page_timers": block.page_timers,
                        "browser_metadata": block.browser_metadata,
                        "rankings": {k: asdict(v) for k, v in block.rankings.items()},
                        "checkboxes": {
                            k: asdict(v) for k, v in block.checkboxes.items()
                        },
                        "diagnostics": [asdict(item) for item in block.diagnostics],
                    }
                    for block_id, block in packages.items()
                }
                for field, packages in (
                    ("timed_blocks", archive.timed_blocks),
                    ("metadata_blocks", archive.metadata_blocks),
                )
            },
            "humanize_schema": archive.humanize_schema,
            "questions": archive.questions,
            "side_by_side": archive.side_by_side,
            "diagnostics": [asdict(item) for item in archive.diagnostics],
            "rankings": {k: asdict(v) for k, v in archive.rankings.items()},
            "checkboxes": {k: asdict(v) for k, v in archive.checkboxes.items()},
        }
    if report.scenario_list is not None:
        document.update(
            scenario_list=report.scenario_list.to_dict(),
            scenario_list_method=report.scenario_list_method,
        )
    try:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=report_path.parent) as directory:
            temporary = prepare_private_file(Path(directory) / "report.json")
            temporary.write_text(
                json.dumps(document, indent=2, ensure_ascii=False), encoding="utf-8"
            )
            # Publish only after a complete write, without replacing a competing writer.
            os.link(temporary, report_path)
    except (OSError, TypeError, ValueError) as exc:
        error("QSF_REPORT_WRITE_ERROR", str(exc), exit_code=EXIT_ERROR)

    if report.captcha_ids:
        error(
            "QSF_HUMAN_VERIFICATION_REQUIRED",
            f"CAPTCHA requires human verification at {', '.join(report.captcha_ids)}.",
            suggestion="Inspect the source settings and question locations in the saved report.",
            details=[summary],
            exit_code=EXIT_VALIDATION,
        )
    if strict and review_required:
        error(
            "QSF_REVIEW_REQUIRED",
            "The QSF has review findings; no Survey file was written.",
            suggestion="Inspect the saved report. Omit --strict to save a draft for revision.",
            details=[summary],
            exit_code=EXIT_VALIDATION,
        )
    if not report.survey.questions:
        error(
            "QSF_NO_QUESTIONS",
            "No supported questions were imported; no Survey file was written.",
            suggestion="Inspect the saved report for unsupported source features.",
            details=[summary],
            exit_code=EXIT_VALIDATION,
        )
    try:
        saved = save_new_edsl_object(report.survey, str(output_path))
    except Exception as exc:
        error("QSF_WRITE_ERROR", str(exc), details=[summary], exit_code=EXIT_ERROR)
    warnings = []
    if review_required:
        warnings.append(
            {
                "code": "QSF_REVIEW_REQUIRED",
                "message": f"Draft saved with {diagnostic_count} review findings. Read the report before using it.",
                "report_path": str(report_path),
            }
        )
    output({"object_type": "Survey", **summary, "saved": saved}, warnings=warnings)
