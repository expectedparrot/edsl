"""Read integer identifier padding from the name column of an Excel roster."""

from contextlib import closing

from edsl.cli_shared import EXIT_VALIDATION, error


def _integer_name(cell):
    value = cell.value
    if type(value) is not int and not (type(value) is float and value.is_integer()):
        return None
    fmt = cell.number_format
    if fmt != "General" and not (fmt and set(fmt) == {"0"}):
        return None
    number = int(value)
    digits = str(abs(number)).zfill(1 if fmt == "General" else len(fmt))
    return ("-" if number < 0 else "") + digits


def read_excel_name_padding(agents, path, sheet, field, *, apply):
    """Apply source-cell padding, or report the first visible difference during a name check."""
    from openpyxl import load_workbook

    # The ordinary CLI import uses row 1 for headers and retains interior blank rows.
    with closing(load_workbook(path, read_only=True, data_only=False)) as book:
        worksheets = {ws.title.lower(): ws for ws in book.worksheets}
        ws = worksheets[sheet.lower()] if sheet else book.worksheets[0]
        ws.reset_dimensions()  # Match pandas when the file declares a stale used range.
        headers = next(ws.values, ())
        if field not in headers:
            # AgentList imports accept both source headers and normalized keys.
            # Use the same mapping, including suffixes for colliding names.
            from edsl.scenarios.scenario_snakifier import ScenarioSnakifier

            mapping = ScenarioSnakifier([dict.fromkeys(h for h in headers if isinstance(h, str))]).create_key_mapping()
            field = next((original for original, normalized in mapping.items() if normalized == field), field)
        if headers.count(field) != 1:
            if apply:
                error(
                    "VALIDATION_ERROR",
                    f"Expected one worksheet column named {field!r}.",
                    "Give --name-field the exact, unique source header.",
                    exit_code=EXIT_VALIDATION,
                )
            return
        column = headers.index(field) + 1
        for index, (cell,) in enumerate(
            ws.iter_rows(min_row=2, min_col=column, max_col=column)
        ):
            value = cell.value
            name = _integer_name(cell)
            if not apply:
                if name is not None and name != str(int(value)):
                    return (
                        f"{field!r} on {ws.title!r} row {index + 2} stores {value} but shows {name!r}. "
                        "The current check uses stored values. Use --excel-name-padding to check and save the printed IDs."
                    )
                continue
            if index >= len(agents):
                if value is None:
                    continue
                error(
                    "VALIDATION_ERROR",
                    f"Badge at {ws.title!r} row {index + 2} has no imported record.",
                    "Check for a formula or an incomplete record.",
                    exit_code=EXIT_VALIDATION,
                )
            if name is None:
                if value is None or (
                    isinstance(value, str) and cell.data_type not in ("f", "e")
                ):
                    name = value
                else:
                    error(
                        "VALIDATION_ERROR",
                        f"Unsupported Excel badge at {ws.title!r} row {index + 2} (format {cell.number_format!r}).",
                        "Store the identifier as text or use an integer with General or a simple zero mask such as 000.",
                        exit_code=EXIT_VALIDATION,
                    )
            agents[index].name = name
