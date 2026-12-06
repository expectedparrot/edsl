"""Write Results CSV rows and optionally summarize the cells written."""

import csv
import json
from collections import Counter

from edsl.cli_shared import EXIT_USAGE, error, private_output


def csv_cell(value, field, row_number):
    """Encode a structured cell before writing, previewing, or counting it."""
    if isinstance(value, (list, tuple, dict)):
        try:
            return json.dumps(value, ensure_ascii=False, allow_nan=False)
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"Cannot encode CSV field {field!r} in data row {row_number} as JSON: {exc}"
            ) from exc
    return value


def write_csv(path, headers, rows, count_by=None, *, preview_rows=None):
    if count_by is not None and count_by not in headers:
        error(
            "USAGE_ERROR",
            f"Unknown output header for --count-by: {count_by!r}.",
            suggestion=f"Choose one of the output headers: {', '.join(headers)}.",
            exit_code=EXIT_USAGE,
        )
    index = headers.index(count_by) if count_by is not None else None
    counts = Counter()
    row_count = 0
    preview = []
    with private_output(path) as temporary, temporary.open(
        "w", encoding="utf-8", newline=""
    ) as stream:
        writer = csv.writer(stream)
        writer.writerow(headers)
        for row in rows:
            row = [csv_cell(cell, field, row_count + 1) for field, cell in zip(headers, row)]
            writer.writerow(row)
            row_count += 1
            if preview_rows and row_count <= preview_rows:
                preview.append({name: "" if cell is None else str(cell)
                                for name, cell in zip(headers, row)})
            if index is not None:
                cell = row[index]
                counts["" if cell is None else str(cell)] += 1

    receipt = {"row_count": row_count}
    if index is not None:
        receipt["count_by"] = {
            "header": count_by,
            "distinct_values": len(counts),
            "counts": [{"value": value, "rows": n} for value, n in counts.most_common(20)],
            "truncated": len(counts) > 20,
        }
    if preview_rows:
        receipt["preview"] = {"rows": preview, "truncated": row_count > preview_rows}
    return receipt
