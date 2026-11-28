"""Check CSV input before a study handoff or list import."""

from edsl.cli_shared import EXIT_VALIDATION, error
from edsl.scenarios.sources.csv_source import CSVRecordError, CSVSource


def report_csv_error(exc, path, *, preview=False):
    details = {"path": str(path), **exc.details}
    if preview and exc.fields is not None:
        # Bound both dimensions independently of a malformed file's size.
        for name, cells in (
            ("header_preview", exc.header),
            ("fields_preview", exc.fields),
        ):
            details[name] = [s if len(s) <= 100 else s[:99] + "…" for s in cells[:12]]

    error(
        "INVALID_CSV",
        str(exc),
        suggestion="Check the reported record against the header. Quote fields containing commas or newlines and double any quotes inside a quoted field. Check for missing delimiters.",
        details=[details],
        exit_code=EXIT_VALIDATION,
    )


def inspect_csv(path, sample_size):
    try:
        header, records = CSVSource(str(path), validate_rows=True).read_table()
        sample = []
        count = 0
        for row in records:
            count += 1
            if len(sample) < sample_size:
                sample.append(row)
        return {
            "path": str(path),
            "format": "csv",
            "headers": header,
            "column_count": len(header),
            "row_count": count,
            "sample": sample,
        }
    except CSVRecordError as exc:
        report_csv_error(exc, path, preview=sample_size > 0)
