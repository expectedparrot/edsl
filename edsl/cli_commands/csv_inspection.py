"""Check CSV input before a study handoff or list import."""

from edsl.cli_shared import EXIT_VALIDATION, error
from edsl.scenarios.sources.csv_source import CSVRecordError, CSVSource


def report_csv_error(exc):
    error(
        "INVALID_CSV",
        str(exc),
        suggestion="Check the reported record against the header. Quote fields containing commas or newlines and double any quotes inside a quoted field. Check for missing delimiters.",
        details=[exc.details],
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
        return {"format": "csv", "headers": header, "column_count": len(header), "row_count": count, "sample": sample}
    except CSVRecordError as exc:
        report_csv_error(exc)
