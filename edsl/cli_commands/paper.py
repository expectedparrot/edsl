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


def set_print_defaults(schema, **values):
    """Set these under ``survey.paper.print_defaults``, leaving out any that are None."""
    values = {name: value for name, value in values.items() if value is not None}
    if values:
        section = schema
        for key in ("survey", "paper", "print_defaults"):
            section[key] = section.get(key) or {}
            section = section[key]
        section.update(values)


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
@click.option(
    "--card-logo",
    type=FILE,
    help="Image file for a card's logo. Without it, the schema's card logo is "
    "fetched from your asset library.",
)
@click.option("--page-size", type=PAGE_SIZE)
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
    collection_mode,
    collection_instructions,
    card_logo,
):
    """Render a local proof without registering a live collection."""
    from edsl.surveys.paper import render_paper
    from edsl.surveys.paper_card import load_card_logo

    from .humanize import (
        _load_survey_object,
        _read_json_or_gzip,
        _validate_humanize_schema,
    )

    _different(destination, survey, schema)
    study = _load_survey_object(survey, local=True)
    settings = _read_json_or_gzip(schema) if schema else {}
    set_print_defaults(
        settings,
        page_size=page_size,
        collection_mode=collection_mode,
        collection_instructions=collection_instructions,
    )
    if settings:
        _validate_humanize_schema(study, settings, survey)
    pdf, layout = render_paper(
        study,
        title,
        humanize_schema=settings,
        fillable=fillable,
        card_logo=load_card_logo(settings, card_logo),
    )
    with private_output(destination) as target:
        target.write_bytes(pdf)
    output(
        dict(
            saved=str(destination),
            page_count=layout["page_count"],
            page_size=layout["page_size"],
            collection_mode=settings.get("survey", {})
            .get("paper", {})
            .get("print_defaults", {})
            .get("collection_mode", "proctor"),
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
    "--name",
    help="Name for this print run, unique within the survey (up to 100 characters). Defaults to the paper size and date.",
)
@click.option(
    "--packets",
    type=click.IntRange(0, 500),
    help="Unique sets, up to 500 printed pages total. 0 allows single-page photocopies on paper-only forms.",
)
@click.option("--page-size", type=PAGE_SIZE)
@click.option("--variants", type=FILE, help="JSON list of named question subsets and packet counts for one mixed print run.")
@click.option(
    "--transcribe-handwriting/--no-transcribe-handwriting",
    default=None,
    help="Disclose optional AI handwriting drafts. Uploads do not spend EP credits.",
)
@click.option("-o", "--output", "destination", required=True, type=DEST)
@_guard
def create(
    uuid,
    name,
    packets,
    variants,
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
            name=name,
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


@paper.command("rename")
@click.argument("uuid", type=click.UUID)
@click.argument("name")
@click.option("--form", type=click.UUID)
@_guard
def rename(uuid, name, form):
    """Rename a print run. Names are unique within a survey."""
    client = _client()
    form = _form(client, uuid, form)
    output(dict(uuid=form, **client.rename_paper_form(str(uuid), form, name)))


@paper.command("upload")
@click.argument("uuid", type=click.UUID)
@click.argument("scan", type=FILE)
@click.option("--form", type=click.UUID)
@click.option(
    "--idempotency-key",
    type=click.UUID,
    help="Preserve this UUID when retrying the same file.",
)
@click.option(
    "--transcribe", is_flag=True,
    help="Queue handwriting and proofreading drafts using the owner's EP credits.",
)
@_guard
def upload(uuid, scan, form, idempotency_key, transcribe):
    """Submit a stack or photo to a registered form for processing."""
    if transcribe and not form:
        raise click.UsageError("Specify --form for paid transcription.")
    client = _client()
    form = _form(client, uuid, form)
    key = str(idempotency_key or uuid4())
    try:
        receipt = client.upload_paper_scan(
            str(uuid), form, str(scan), idempotency_key=key, transcribe=transcribe
        )
    except Exception as exc:
        error(
            "REMOTE_ERROR",
            str(exc),
            suggestion=f"Retry the same file with --idempotency-key {key}.",
            exit_code=EXIT_REMOTE,
        )
    output(dict(form_uuid=form, upload=receipt))


@paper.command("status")
@click.argument("uuid", type=click.UUID)
@click.option("--form", type=click.UUID)
@_guard
def status(uuid, form):
    """List uploads, queued work, missing sheets and review counts."""
    client = _client()
    form = _form(client, uuid, form)
    uploads = client.get_paper_uploads(str(uuid), form)
    for upload in uploads:
        upload["pages"] = [
            {k: v for k, v in p.items() if k not in ("answers", "issues")}
            for p in upload["pages"]
        ]
    output(dict(form_uuid=form, uploads=uploads))


@paper.command("review")
@click.argument("uuid", type=click.UUID)
@click.option("--form", type=click.UUID)
@click.option("--upload", type=click.UUID)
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
def review(uuid, form, upload, index, sheet, destination):
    """List pending answers and issues, or download a selected scan for comparison."""
    if (index is not None or destination or sheet != 1) and not (
        upload and index is not None and destination
    ):
        raise click.UsageError(
            "Use --upload, --index and --output together to save a scan."
        )
    client = _client()
    form = _form(client, uuid, form)
    if destination:
        data = client.get_paper_preview(str(uuid), form, str(upload), index, sheet=sheet)
        with private_output(destination) as target:
            target.write_bytes(data)
        output(dict(saved=str(destination), sheet=sheet))
        return
    items = [
        dict(upload=u["uuid"], index=i, **p)
        for u in client.get_paper_uploads(str(uuid), form)
        if not upload or u["uuid"] == str(upload)
        for i, p in enumerate(u["pages"])
        # A page can't be reviewed while its drafts are being made.
        if p["status"] == "review" and not p.get("drafting")
    ]
    output(dict(form_uuid=form, pending=items))


@paper.command("transcribe")
@click.argument("uuid", type=click.UUID)
@click.option("--form", required=True, type=click.UUID)
@click.option("--upload", required=True, type=click.UUID)
@click.option("--index", type=click.IntRange(min=0))
@click.option("--question", help="One marked field name from handwriting_fields.")
@click.option("--all", "all_fields", is_flag=True, help="Queue all remaining drafts in this upload.")
@_guard
def transcribe(uuid, form, upload, index, question, all_fields):
    """Use the survey owner's EP credits for drafts. A human must review them."""
    if all_fields:
        if index is not None or question is not None:
            raise click.UsageError("Use --all without --index or --question.")
        output(_client().request_paper_upload_drafts(str(uuid), str(form), str(upload)))
        return
    if index is None or not question:
        raise click.UsageError("Specify --all or both --index and --question.")
    output(
        _client().request_paper_draft(
            str(uuid), str(form), str(upload), index, question_name=question
        )
    )


@paper.command("resolve")
@click.argument("uuid", type=click.UUID)
@click.option("--form", type=click.UUID)
@click.option("--upload", required=True, type=click.UUID)
@click.option("--index", required=True, type=click.IntRange(min=0))
@click.option(
    "--answers",
    type=FILE,
    help="Complete, verified JSON answer object. Use null for skipped questions.",
)
@click.option("--discard", is_flag=True)
@click.option("--yes", is_flag=True, help="Confirm discarding a pending submission.")
@_guard
def resolve(uuid, form, upload, index, answers, discard, yes):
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
            str(upload),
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


def _job_settings(schema, page_size):
    from .humanize import _read_json_or_gzip

    settings = _read_json_or_gzip(schema) if schema else {}
    set_print_defaults(settings, page_size=page_size)
    return settings


def _load_job(path):
    from edsl.jobs import Jobs
    from edsl.surveys import Survey

    from .humanize import _load_costable_object

    obj = _load_costable_object(Path(path), local=True)
    if not isinstance(obj, (Jobs, Survey)):
        raise ValueError(f"Expected a Jobs or Survey object, got {type(obj).__name__}.")
    return obj


@click.command("export-pdf")
@click.argument("job", type=click.Path(exists=True))
@click.option("--title", default="Survey", show_default=True)
@click.option("--schema", type=FILE, help="Optional Humanize JSON with paper settings.")
@click.option("--page-size", type=PAGE_SIZE)
@click.option(
    "--card-logo",
    type=FILE,
    help="Image file for a card's logo. Without it, the schema's card logo is "
    "fetched from your asset library.",
)
@click.option(
    "--transcribe-model",
    help="Vision model that will read handwriting and unclear marks, such as gpt-4o. "
    "Prints an AI notice; read-scans --form uses it by default.",
)
@click.option("-o", "--output", "destination", type=DEST, required=True)
@_guard
def export_job_pdf(job, title, schema, page_size, card_logo, transcribe_model, destination):
    """Print one scannable version per scenario, to photocopy and read locally.

    JOB is a Jobs or Survey file without agents. Read the scans with
    ep jobs read-scans JOB SCANS --form PDF, passing this blank PDF.
    """
    from edsl.surveys.paper_card import load_card_logo
    from edsl.surveys.paper_local import build_forms

    _different(destination, job, schema)
    settings = _job_settings(schema, page_size)
    pdf, form = build_forms(
        _load_job(job),
        title,
        humanize_schema=settings,
        transcribe_model=transcribe_model,
        card_logo=load_card_logo(settings, card_logo),
    )
    with private_output(destination) as target:
        target.write_bytes(pdf)
    output(
        dict(
            saved=str(destination),
            form_id=form["form_id"],
            versions=form["versions"],
            pages_per_version=form["pages"],
            reusable=True,
            transcribe_model=transcribe_model,
        ),
        warnings=form["warnings"],
    )


@click.command("read-scans")
@click.argument("job", type=click.Path(exists=True))
@click.argument("scans", nargs=-1, required=True, type=FILE)
@click.option(
    "--form",
    "form_pdf",
    type=FILE,
    help="The blank PDF from export-pdf. Supplies the title, schema and page size.",
)
@click.option("--title", default=None, help="The title used when printing (default Survey).")
@click.option("--schema", type=FILE, help="The Humanize JSON used when printing.")
@click.option("--page-size", type=PAGE_SIZE, help="The page size used when printing.")
@click.option(
    "--corrections",
    type=FILE,
    help='JSON of reviewed values by copy and field, e.g. {"copy-0001": {"why": "text"}}.',
)
@click.option(
    "--review-job",
    "review_job_path",
    type=DEST,
    help="Save an EDSL Job that asks a vision model to read each flagged field. Run it with ep run.",
)
@click.option(
    "--readings",
    type=click.Path(exists=True, path_type=Path),
    help="Results of running the --review-job Job. Applied before --corrections.",
)
@click.option(
    "--transcribe-model",
    help="Vision model for what the scanner cannot settle, such as gpt-4o. "
    "Defaults to the model saved with --form. Calls the provider.",
)
@click.option("--no-transcribe", is_flag=True, help="Do not call a model, even one saved with the form.")
@click.option(
    "--review-survey",
    "review_survey_path",
    type=DEST,
    help="Save a Job for people to settle what remains, for ep humanize create --scenario_method single_scenario.",
)
@click.option(
    "--review-dir",
    type=click.Path(file_okay=False, path_type=Path),
    help="Save each handwriting or flagged crop as copy-NNNN.FIELD.png.",
)
@click.option("--report", "report_path", type=DEST, help="Save the full review report as JSON.")
@click.option(
    "--revise",
    is_flag=True,
    help="Save a new revision of an existing Results .ep, keeping its Expected Parrot link.",
)
@click.option("-o", "--output", "destination", type=DEST, required=True)
@_guard
def read_scans_command(
    job, scans, form_pdf, title, schema, page_size, corrections, review_job_path,
    readings, transcribe_model, no_transcribe, review_survey_path, review_dir,
    report_path, revise, destination,
):
    """Turn scanned paper copies into Results. Each complete copy is one Result.

    SCANS are PDFs or images with one sheet per page, in any number. Keep each
    copy's pages together and in order. Photocopies of the same version count
    separately. Unclear marks and handwriting are None and listed for review.
    """
    from edsl.cli_shared import save_edsl_object
    from edsl.surveys.paper_local import form_settings, read_paper_results

    _different(destination, job, *scans)
    if form_pdf:
        if title is not None or schema or page_size:
            raise click.UsageError("--form already supplies --title, --schema and --page-size.")
        printed = form_settings(form_pdf)
        title, settings = printed["title"], printed["humanize_schema"]
        transcribe_model = transcribe_model or printed.get("transcribe_model")
    else:
        title = "Survey" if title is None else title
        settings = _job_settings(schema, page_size)
    fixes = json.loads(corrections.read_text(encoding="utf8")) if corrections else None
    if fixes is not None and not isinstance(fixes, dict):
        raise ValueError("Corrections must be a JSON object keyed by copy.")
    if no_transcribe or readings:
        transcribe_model = None
    loaded = None
    if readings:
        from edsl.results import Results

        from .humanize import _load_costable_object

        loaded = _load_costable_object(readings, local=True)
        if not isinstance(loaded, Results):
            raise ValueError("--readings expects the Results of running the review Job.")
    import contextlib
    import sys

    # Remote inference prints progress; stdout must stay one JSON document.
    with contextlib.redirect_stdout(sys.stderr):
        results, report = read_paper_results(
            _load_job(job),
            scans,
            title=title,
            humanize_schema=settings,
            corrections=fixes,
            readings=loaded,
            transcribe_model=transcribe_model,
            review_dir=review_dir,
            make_review_job=bool(review_job_path),
            make_review_survey=bool(review_survey_path),
        )
    pending = report.pop("review_job", None)
    people = report.pop("review_survey", None)
    if not report["copies"]:
        raise ValueError(
            "No complete copies were read. "
            + "; ".join(f"{r['file']} page {r['page']}: {r['reason']}" for r in report["rejected"][:5])
        )
    if revise:
        if destination.suffix != ".ep" or not destination.exists():
            raise click.UsageError("--revise updates an existing Results .ep package.")
        info = results.git.save(destination, allow_new_commit=True, sync_coop=False)
        saved = dict(path=str(destination), format="ep", object_type="Results", commit=info.get("commit"))
    else:
        saved = save_edsl_object(results, str(destination), sync_coop=False)
    review_survey_saved = None
    if review_survey_path and people is not None:
        _different(review_survey_path, destination, job, *scans)
        review_survey_saved = save_edsl_object(people, str(review_survey_path), sync_coop=False)
    review_job_saved = None
    if review_job_path and pending is not None:
        _different(review_job_path, destination, job, *scans)
        review_job_saved = save_edsl_object(pending, str(review_job_path), sync_coop=False)
    if report_path:
        _different(report_path, destination, job, *scans)
        with private_output(report_path) as target:
            target.write_text(json.dumps(report, indent=2), encoding="utf8")
    notes = []
    if report["rejected"]:
        notes.append(f"{len(report['rejected'])} page(s) were not read. See data.rejected.")
    commands = []
    if review_job_saved:
        commands.append(f"ep run {review_job_path} --model gpt-4o --output readings.ep")
    if review_survey_saved:
        commands.append(
            f"ep humanize create --jobs {review_survey_path} --scenario_method single_scenario "
            '--name "Review paper scans"'
        )
    if report["needs_people"]:
        notes.append(
            f"{report['needs_people']} answer(s) need a person. "
            + (
                "Take the review survey in Humanize, then pass its responses as --readings."
                if review_survey_saved
                else "Add --review-survey to review them in Humanize, or supply --corrections."
            )
        )
    needs_people = [item for item in report["review"] if item["issues"]]
    output(
        dict(
            saved=saved,
            form_id=report["form_id"],
            copies=report["copies"],
            transcribe_model=transcribe_model,
            needs_people=report["needs_people"],
            rejected=report["rejected"][:50],
            review=needs_people[:50],
            review_truncated=len(needs_people) > 50,
            decided=sum(len(item["notes"]) for item in report["review"]),
            review_job=review_job_saved,
            review_survey=review_survey_saved,
            next_commands=commands,
        ),
        warnings=notes,
    )
