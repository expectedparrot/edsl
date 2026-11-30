"""Read-only reconciliation of a register against published remote Results IDs."""

import csv
from collections import Counter
from pathlib import Path
from uuid import UUID

import click

from edsl.cli_shared import (
    EXIT_ERROR,
    EXIT_REMOTE,
    EXIT_USAGE,
    EXIT_VALIDATION,
    error,
    output,
    private_output,
)


def _id_key(value):
    try:
        return UUID(str(value))
    except ValueError:
        return value


def same_receipt(issued, supplied):
    return _id_key(issued) == _id_key(supplied)


def _read_register(source, job_column, receipt_column):
    with source.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, strict=True)
        fields = reader.fieldnames or []
        if len(set(fields)) != len(fields) or not all(f.strip() for f in fields):
            raise ValueError("Give each CSV column a distinct, nonblank name.")
        if job_column == receipt_column or not {job_column, receipt_column} <= set(
            fields
        ):
            raise ValueError(
                f"Select two distinct job and receipt columns from {fields}."
            )
        if {"published_receipt", "finding"}.intersection(fields):
            raise ValueError(
                "The source already contains a published_receipt or finding column. Rename it before auditing."
            )
        rows = []
        for row in reader:
            if None in row or None in row.values() or not row[job_column].strip():
                raise ValueError(
                    f"Missing job ID or invalid column count on CSV line {reader.line_num}."
                )
            rows.append(row)
    return fields, rows


def _job_publication(coop, job):
    from edsl.coop.exceptions import CoopServerResponseError

    try:
        status = coop.new_remote_inference_get(job_uuid=job)
    except CoopServerResponseError as exc:
        if exc.status_code in (403, 404):
            return False, ""
        raise
    if not status.get("job_uuid") or not same_receipt(status["job_uuid"], job):
        raise ValueError(
            f"The service returned a different or missing job ID for {job}."
        )
    if not status.get("status") or "results_uuid" not in status:
        raise ValueError(f"The service returned an incomplete publication record for {job}.")
    return True, status["results_uuid"] or ""


def _finding(visible, issued, filed):
    if not visible:
        return "unverified"
    if not issued:
        return "unpublished"
    if not filed:
        return "missing on sheet"
    return "matched" if same_receipt(issued, filed) else "mismatch"


@click.command(
    "audit-receipts",
    short_help="Check a CSV of job and Results IDs against remote publication records.",
)
@click.argument("source", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option(
    "--job-column",
    default="job_uuid",
    show_default=True,
    help="Column containing remote job IDs.",
)
@click.option(
    "--receipt-column",
    default="results_uuid",
    show_default=True,
    help="Column containing Results receipts to check.",
)
@click.option(
    "--exceptions-only",
    is_flag=True,
    help="Write only rows whose receipt does not match.",
)
@click.option(
    "--output",
    "-o",
    "output_path",
    required=True,
    type=click.Path(dir_okay=False, path_type=Path),
    help="Separate CSV with the original columns plus published_receipt and finding.",
)
def audit_receipts(source, job_column, receipt_column, exceptions_only, output_path):
    """Audit one row at a time using metadata. Answers stay on the server.

    Each distinct job is looked up once. Findings are matched, mismatch, missing
    on sheet, unpublished, or unverified (the lookup was forbidden or not found).
    Original row order, duplicates and cell text are preserved.
    """
    from edsl.coop import Coop

    if (
        output_path.resolve() == source.resolve()
        or output_path.suffix.lower() != ".csv"
    ):
        error(
            "USAGE_ERROR", "Choose a separate .csv destination.", exit_code=EXIT_USAGE
        )
    try:
        fields, rows = _read_register(source, job_column, receipt_column)
    except (ValueError, OSError, csv.Error) as exc:
        error("VALIDATION_ERROR", str(exc), exit_code=EXIT_VALIDATION)
    publications = {}
    counts = Counter()
    try:
        coop = Coop()
        for row in rows:
            job = row[job_column].strip()
            key = _id_key(job)
            if key not in publications:
                publications[key] = _job_publication(coop, job)
            visible, issued = publications[key]
            finding = _finding(visible, issued, row[receipt_column].strip())
            row.update(published_receipt=issued, finding=finding)
            counts[finding] += 1
    except Exception as exc:
        error(
            "REMOTE_ERROR",
            str(exc),
            suggestion="Check access and connectivity, then retry the audit.",
            exit_code=EXIT_REMOTE,
        )
    try:
        with private_output(output_path) as tmp, tmp.open(
            "w", encoding="utf-8", newline=""
        ) as stream:
            writer = csv.DictWriter(
                stream, fieldnames=[*fields, "published_receipt", "finding"]
            )
            writer.writeheader()
            writer.writerows(
                row
                for row in rows
                if not exceptions_only or row["finding"] != "matched"
            )
    except (OSError, csv.Error) as exc:
        error("SAVE_ERROR", str(exc), exit_code=EXIT_ERROR)
    output(
        {
            "rows_checked": len(rows),
            "jobs_checked": len(publications),
            "findings": dict(counts),
            "saved": {
                "path": str(output_path),
                "rows": len(rows) - (counts["matched"] if exceptions_only else 0),
            },
        }
    )
