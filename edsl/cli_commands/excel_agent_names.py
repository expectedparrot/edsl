"""Recover the text of integer badge IDs from Excel's simple zero masks."""

from contextlib import closing

from edsl.cli_shared import EXIT_VALIDATION, error


def apply_excel_name_padding(agents, path, sheet, field):
    from openpyxl import load_workbook

    # The standard CLI Excel import uses row 1 for headers and retains interior
    # blank rows. Read the same worksheet rows with their number formats.
    with closing(load_workbook(path, read_only=True, data_only=False)) as book:
        worksheets = {ws.title.lower(): ws for ws in book.worksheets}
        ws = worksheets[sheet.lower()] if sheet else book.worksheets[0]
        # Some spreadsheet producers leave a stale used-range in the file.
        # pandas resets it too when reading the trait data.
        ws.reset_dimensions()
        headers = next(ws.values, ())
        if headers.count(field) != 1:
            error(
                "VALIDATION_ERROR",
                f"Expected one worksheet column named {field!r}.",
                "Give --name-field the exact, unique source header.",
                exit_code=EXIT_VALIDATION,
            )
        column = headers.index(field) + 1
        for index, (cell,) in enumerate(
            ws.iter_rows(min_row=2, min_col=column, max_col=column)
        ):
            value = cell.value
            if index >= len(agents):
                if value is None:
                    continue
                error(
                    "VALIDATION_ERROR",
                    f"Badge at {ws.title!r} row {index + 2} has no imported record.",
                    "Check for a formula or an incomplete record.",
                    exit_code=EXIT_VALIDATION,
                )
            if value is None or (
                isinstance(value, str) and cell.data_type not in ("f", "e")
            ):
                agents[index].name = value
                continue
            fmt = cell.number_format
            if (
                type(value) is int or (type(value) is float and value.is_integer())
            ) and (fmt == "General" or (fmt and set(fmt) == {"0"})):
                number = int(value)
                width = 1 if fmt == "General" else len(fmt)
                agents[index].name = ("-" if number < 0 else "") + str(
                    abs(number)
                ).zfill(width)
                continue
            error(
                "VALIDATION_ERROR",
                f"Unsupported Excel badge at {ws.title!r} row {index + 2} (format {fmt!r}).",
                "Store the identifier as text or use an integer with General or a simple zero mask such as 000.",
                exit_code=EXIT_VALIDATION,
            )
