"""PDF proofs, local test submissions and registered paper forms."""

from __future__ import annotations

import json
import warnings
from functools import wraps
from pathlib import Path
from uuid import uuid4

import click
from requests import RequestException

from edsl.cli_shared import (
    EXIT_REMOTE,
    EXIT_USAGE,
    EXIT_VALIDATION,
    error,
    output,
    private_output,
)

PAGE_SIZE = click.Choice(["letter", "a4", "4x6", "5x7", "half-letter", "a5"])
FILE = click.Path(exists=True, dir_okay=False, path_type=Path)
DEST = click.Path(dir_okay=False, path_type=Path)


def collection_options(fn):
    fn = click.option(
        "--collection-mode",
        type=click.Choice(["proctor", "self_upload", "either"]),
        help="Ask for hand-in, phone upload, or either. Staff can always scan.",
    )(fn)
    return click.option(
        "--collection-instructions",
        help="Replace the printed return instructions (up to 100 characters).",
    )(fn)


def set_collection_options(paper, mode, phone_upload, instructions):
    """Replace inherited aliases together, validating explicit combinations."""
    if mode is not None:
        if phone_upload is not None and phone_upload != (mode != "proctor"):
            raise ValueError("--collection-mode conflicts with the phone upload flag.")
        paper.pop("phone_upload", None)
        paper["collection_mode"] = mode
    elif phone_upload is not None:
        paper.pop("collection_mode", None)
        paper["phone_upload"] = phone_upload
    if instructions is not None:
        paper["collection_instructions"] = instructions


def _client():
    from edsl.coop import Coop

    return Coop()


def _guard(fn):
    @wraps(fn)
    def run(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except click.UsageError as exc:
            error("USAGE_ERROR", str(exc), exit_code=EXIT_USAGE)
        except RequestException as exc:
            error("REMOTE_ERROR", str(exc), exit_code=EXIT_REMOTE)
        except (ValueError, TypeError, ImportError, OSError) as exc:
            error("VALIDATION_ERROR", str(exc), exit_code=EXIT_VALIDATION)
        except Exception as exc:
            if isinstance(exc, click.ClickException):
                raise
            error("REMOTE_ERROR", str(exc), exit_code=EXIT_REMOTE)

    return run


def _different(destination, *sources):
    if any(s and Path(s).resolve() == destination.resolve() for s in sources):
        raise ValueError("Choose a separate output path to preserve the input.")


@click.command("export-pdf")
@collection_options
@click.argument("survey", type=click.Path(exists=True))
@click.option("--schema", type=FILE, help="Optional Humanize JSON or JSON.gz.")
@click.option("--page-size", type=PAGE_SIZE)
@click.option(
    "--phone-upload/--no-phone-upload",
    default=None,
    help="Preview the upload notice with a non-working QR.",
)
@click.option("--title", default="Survey", show_default=True)
@click.option(
    "--fillable", is_flag=True, help="Add interactive PDF fields for manual testing."
)
@click.option("-o", "--output", "destination", type=DEST, required=True)
@_guard
def export_pdf(
    survey,
    schema,
    title,
    fillable,
    destination,
    page_size,
    phone_upload,
    collection_mode,
    collection_instructions,
):
    """Render a local proof without registering a live collection."""
    from edsl.surveys.paper import render_paper

    from .humanize import (
        _load_survey_object,
        _read_json_or_gzip,
        _validate_humanize_schema,
    )

    _different(destination, survey, schema)
    study = _load_survey_object(survey, local=True)
    settings = _read_json_or_gzip(schema) if schema else {}
    if (
        page_size
        or phone_upload is not None
        or collection_mode
        or collection_instructions is not None
    ):
        survey_settings = settings["survey"] = settings.get("survey") or {}
        opts = survey_settings["paper"] = survey_settings.get("paper") or {}
        if page_size:
            opts["page_size"] = page_size
        set_collection_options(
            opts, collection_mode, phone_upload, collection_instructions
        )
    if settings:
        _validate_humanize_schema(study, settings, survey)
    pdf, layout = render_paper(
        study, title, humanize_schema=settings, fillable=fillable
    )
    with private_output(destination) as target:
        target.write_bytes(pdf)
    output(
        dict(
            saved=str(destination),
            page_count=layout["page_count"],
            page_size=layout["page_size"],
            collection_mode=layout["collection_mode"],
            fillable=fillable,
            registered=False,
            online=layout.get("online", []),
        ),
        warnings=layout["warnings"],
    )


@click.command("fill")
@click.argument("pdf", type=FILE)
@click.option(
    "--answers",
    type=FILE,
    required=True,
    help="JSON object by question name, or an array in packet order.",
)
@click.option("-o", "--output", "destination", required=True, type=DEST)
@_guard
def fill_pdf_command(pdf, answers, destination):
    """Mark a separate TEST COPY of an EDSL form. Does not upload anything."""
    from edsl.surveys.paper_fill import fill_pdf

    _different(destination, pdf, answers)
    rows = json.loads(answers.read_text(encoding="utf8"))
    with private_output(destination) as target:
        result = fill_pdf(pdf, rows, target)
    notes = (
        [
            "This test PDF retains live QR codes. Use a dedicated test survey for uploads."
        ]
        if result["registered"]
        else []
    )
    output(dict(saved=str(destination), **result), warnings=notes)


@click.group("paper", invoke_without_command=True)
@click.pass_context
def paper(ctx):
    """Print forms, upload scans and resolve paper responses."""
    if ctx.invoked_subcommand is None:
        output(
            {
                "commands": ctx.command.list_commands(ctx),
                "help": "Use ep humanize paper COMMAND --help.",
            }
        )


paper.add_command(fill_pdf_command)


@paper.command("create")
@collection_options
@click.argument("uuid", type=click.UUID)
@click.option(
    "--packets",
    type=click.IntRange(0, 500),
    help="Unique sets, up to 500 printed pages total. 0 allows single-page photocopies on paper-only forms.",
)
@click.option("--page-size", type=PAGE_SIZE)
@click.option("--variants", type=FILE, help="JSON list of named question subsets and packet counts for one mixed print run.")
@click.option("--phone-upload/--no-phone-upload", default=None)
@click.option(
    "--transcribe-handwriting/--no-transcribe-handwriting",
    default=None,
    help="Disclose optional AI handwriting drafts. Uploads do not spend EP credits.",
)
@click.option("-o", "--output", "destination", required=True, type=DEST)
@_guard
def create(
    uuid,
    packets,
    variants,
    phone_upload,
    transcribe_handwriting,
    destination,
    page_size,
    collection_mode,
    collection_instructions,
):
    """Register a form using the deployed defaults and save the printable PDF."""
    if variants is not None:
        variants = json.loads(variants.read_text(encoding="utf8"))
        if not isinstance(variants, list) or not variants or packets is not None:
            raise ValueError("Use --variants with a nonempty list and omit --packets.")
    with private_output(destination) as target, warnings.catch_warnings(record=True):
        details = _client().create_paper_form(
            str(uuid),
            str(target),
            phone_upload=phone_upload,
            collection_mode=collection_mode,
            collection_instructions=collection_instructions,
            packets=packets,
            variants=variants,
            page_size=page_size,
            transcribe_handwriting=transcribe_handwriting,
        )
    details.pop("pdf")
    notices = details.pop("warnings", [])
    output(dict(saved=str(destination), **details), warnings=notices)


@paper.command("list")
@click.argument("uuid", type=click.UUID)
@_guard
def list_forms(uuid):
    """List registered forms for a Humanize UUID."""
    output({"forms": _client().list_paper_forms(str(uuid))})


def _form(client, uuid, form):
    if form:
        return str(form)
    forms = client.list_paper_forms(str(uuid))
    if len(forms) != 1:
        raise ValueError(
            "Use --form UUID when multiple forms exist. Register a form first if none exist."
        )
    return forms[0]["uuid"]


@paper.command("upload")
@click.argument("uuid", type=click.UUID)
@click.argument("scan", type=FILE)
@click.option("--form", type=click.UUID)
@click.option(
    "--upload-id",
    type=click.UUID,
    help="Preserve this UUID when retrying the same file.",
)
@click.option(
    "--transcribe", is_flag=True,
    help="Queue handwriting and proofreading drafts using the owner's EP credits.",
)
@_guard
def upload(uuid, scan, form, upload_id, transcribe):
    """Submit a stack or photo to a registered form for processing."""
    if transcribe and not form:
        raise click.UsageError("Specify --form for paid transcription.")
    client = _client()
    form = _form(client, uuid, form)
    key = str(upload_id or uuid4())
    try:
        batch = client.upload_paper_scan(
            str(uuid), form, str(scan), upload_id=key, transcribe=transcribe
        )
    except Exception as exc:
        error(
            "REMOTE_ERROR",
            str(exc),
            suggestion=f"Retry the same file with --upload-id {key}.",
            exit_code=EXIT_REMOTE,
        )
    output(dict(form_uuid=form, batch=batch))


@paper.command("status")
@click.argument("uuid", type=click.UUID)
@click.option("--form", type=click.UUID)
@_guard
def status(uuid, form):
    """List batches, queued work, missing sheets and review counts."""
    client = _client()
    form = _form(client, uuid, form)
    batches = client.get_paper_batches(str(uuid), form)
    for batch in batches:
        batch["pages"] = [
            {k: v for k, v in p.items() if k not in ("answers", "issues")}
            for p in batch["pages"]
        ]
    output(dict(form_uuid=form, batches=batches))


@paper.command("review")
@click.argument("uuid", type=click.UUID)
@click.option("--form", type=click.UUID)
@click.option("--batch", type=click.UUID)
@click.option(
    "--index",
    type=click.IntRange(min=0),
    help="Zero-based page index returned by review.",
)
@click.option("--sheet", type=click.IntRange(min=1), default=1, show_default=True)
@click.option(
    "-o",
    "--output",
    "destination",
    type=DEST,
    help="Save the selected review sheet as a private JPEG.",
)
@_guard
def review(uuid, form, batch, index, sheet, destination):
    """List pending answers and issues, or download a selected scan for comparison."""
    if (index is not None or destination or sheet != 1) and not (
        batch and index is not None and destination
    ):
        raise click.UsageError(
            "Use --batch, --index and --output together to save a scan."
        )
    client = _client()
    form = _form(client, uuid, form)
    if destination:
        data = client.get_paper_preview(str(uuid), form, str(batch), index, sheet=sheet)
        with private_output(destination) as target:
            target.write_bytes(data)
        output(dict(saved=str(destination), sheet=sheet))
        return
    items = [
        dict(batch=b["uuid"], index=i, **p)
        for b in client.get_paper_batches(str(uuid), form)
        if not b.get("queued") and (not batch or b["uuid"] == str(batch))
        for i, p in enumerate(b["pages"])
        if p["status"] == "review"
    ]
    output(dict(form_uuid=form, pending=items))


@paper.command("transcribe")
@click.argument("uuid", type=click.UUID)
@click.option("--form", required=True, type=click.UUID)
@click.option("--batch", required=True, type=click.UUID)
@click.option("--index", type=click.IntRange(min=0))
@click.option("--question", help="One marked field name from handwriting_fields.")
@click.option("--all", "all_fields", is_flag=True, help="Queue all remaining drafts in this batch.")
@_guard
def transcribe(uuid, form, batch, index, question, all_fields):
    """Use the survey owner's EP credits for drafts. A human must review them."""
    if all_fields:
        if index is not None or question is not None:
            raise click.UsageError("Use --all without --index or --question.")
        output(_client().request_paper_batch_drafts(str(uuid), str(form), str(batch)))
        return
    if index is None or not question:
        raise click.UsageError("Specify --all or both --index and --question.")
    output(
        _client().request_paper_draft(
            str(uuid), str(form), str(batch), index, question_name=question
        )
    )


@paper.command("resolve")
@click.argument("uuid", type=click.UUID)
@click.option("--form", type=click.UUID)
@click.option("--batch", required=True, type=click.UUID)
@click.option("--index", required=True, type=click.IntRange(min=0))
@click.option(
    "--answers",
    type=FILE,
    help="Complete, verified JSON answer object. Use null for skipped questions.",
)
@click.option("--discard", is_flag=True)
@click.option("--yes", is_flag=True, help="Confirm discarding a pending submission.")
@_guard
def resolve(uuid, form, batch, index, answers, discard, yes):
    """Confirm corrected answers or explicitly discard one review."""
    if bool(answers) == discard or discard != yes:
        raise click.UsageError("Supply --answers FILE or --discard --yes.")
    values = json.loads(answers.read_text(encoding="utf8")) if answers else None
    if answers and not isinstance(values, dict):
        raise ValueError("Expected a JSON answer object.")
    client = _client()
    output(
        client.resolve_paper_review(
            str(uuid),
            _form(client, uuid, form),
            str(batch),
            index,
            answers=values,
            discard=discard,
        )
    )


@click.command("print-sheets")
@click.argument("pdf", type=FILE)
@click.option(
    "--stock", type=click.Choice(["letter", "a4"]), default="letter", show_default=True
)
@click.option(
    "--copies",
    type=click.IntRange(1, 500),
    help="Reusable cards only. Defaults to one full sheet.",
)
@click.option("-o", "--output", "destination", type=DEST, required=True)
@_guard
def print_sheets_command(pdf, stock, copies, destination):
    """Arrange feedback cards at actual size with trim guides. Cut before scanning."""
    from edsl.surveys.paper_print import print_sheets

    _different(destination, pdf)
    data, details = print_sheets(pdf.read_bytes(), stock, copies)
    with private_output(destination) as path:
        path.write_bytes(data)
    output(
        dict(saved=str(destination), **details),
        warnings=["Print at 100%. Cut cards apart before scanning."],
    )


paper.add_command(print_sheets_command)
