"""ScenarioList creation commands for the EDSL CLI."""

from __future__ import annotations

import json
import shlex
from pathlib import Path
from tempfile import TemporaryDirectory

import click

from edsl.cli_shared import EXIT_ERROR, EXIT_USAGE, EXIT_VALIDATION, error, load_any_object, output, raw_output_written, save_edsl_object

from .csv_inspection import CSVRecordError, report_csv_error


def register(scenarios_group: click.Group) -> None:
    from . import list_edits
    from .scenario_checks import check_rows
    from .scenario_reshape import pivot, unpivot
    from .scenario_rows import export_scenarios, show

    list_edits.register(scenarios_group, "ScenarioList")
    scenarios_group.add_command(check_rows)
    scenarios_group.add_command(show)
    scenarios_group.add_command(pivot)
    scenarios_group.add_command(unpivot)
    scenarios_group.add_command(export_scenarios)

    from .scenario_files import embed_file_columns, scenario_files

    scenarios_group.add_command(scenario_files)

    @scenarios_group.command("create")
    @click.option("--from-csv", "csv_path", default=None, type=click.Path(exists=True), help="Import complete CSV records, reading fields as text. Use ep inspect FILE.csv to check the layout. For an Excel source use --from-xlsx to retain numeric cell types.")
    @click.option("--column-type", "column_specs", multiple=True, metavar="COLUMN=TYPE",
                  help="CSV header and type before snakifying (str, int, float). Repeat for each typed column; other values stay text.")
    @click.option("--from-xlsx", "xlsx_path", default=None, type=click.Path(exists=True), help="Read Excel cells directly, preserving text IDs, literal codes like NA, and numeric measurements. For one row per measurement column, use ep scenarios unpivot WORKBOOK --sheet NAME.")
    @click.option("--from-file", "file_paths", multiple=True, type=click.Path(exists=True, dir_okay=False), help="Embed one original file per scenario. Repeat for multiple PDFs, images, or other documents.")
    @click.option("--file-key", default=None, help="Scenario field for --from-file attachments (default: file).")
    @click.option("--id-field", default=None, help="With --file-column, include this record ID in attachment errors.")
    @click.option("--file-column", "file_columns", multiple=True, help="Embed files named in this CSV or XLSX column. Use the imported field name. Paths are relative to the table folder. Repeat for more columns.")
    @click.option("--from-image", "image_paths", multiple=True, type=click.Path(exists=True), help="Image file to include. Repeat for multiple images.")
    @click.option("--from-json", "json_source", default=None, help="JSON string or path containing a list of scenario dicts.")
    @click.option("--from-jsonl", "jsonl_path", type=click.Path(exists=True, dir_okay=False), help="Read one JSON object per line, or restore EDSL ScenarioList JSONL.")
    @click.option("--from-list", "list_values", multiple=True, help="Value for one-field scenarios. Repeat for multiple values.")
    @click.option("--filter", "filter_expression", help="Keep matching rows before saving. Uses the same expressions as scenarios transform.")
    @click.option("--field", "list_field", default="value", show_default=True, help="Field name for --from-list.")
    @click.option("--sheet", default=None, help="Excel sheet name. Use ep inspect FILE.xlsx to see sheets and sample rows.")
    @click.option("--snakify/--no-snakify", default=True, show_default=True, help="Normalize field names when supported.")
    @click.option("--image-key", default="image", show_default=True, help="Scenario key for image content.")
    @click.option("--filename-key", default="filename", show_default=True, help="Scenario key for source filenames with --from-file or --from-image.")
    @click.option("--output", "-o", "output_path", required=True, help="Output .ep package or serialized file.")
    def create_scenarios(
        csv_path: str | None,
        column_specs: tuple[str, ...],
        xlsx_path: str | None,
        image_paths: tuple[str, ...],
        file_paths: tuple[str, ...],
        file_key: str | None,
        file_columns: tuple[str, ...],
        id_field: str | None,
        json_source: str | None,
        jsonl_path: str | None,
        filter_expression: str | None,
        list_values: tuple[str, ...],
        list_field: str,
        sheet: str | None,
        snakify: bool,
        image_key: str,
        filename_key: str,
        output_path: str,
    ):
        """Import and optionally filter JSON Lines, tabular records, images, or file attachments.

        \b
        Examples:
          ep scenarios create --from-csv topics.csv --output scenarios.ep
          ep scenarios create --from-csv catalog.csv --column-type price=float --column-type seats=int --output catalog.ep
          ep scenarios create --from-csv topics.csv --no-snakify --output scenarios.ep
          ep scenarios create --from-xlsx topics.xlsx --sheet Sheet1 --output scenarios.ep
          ep scenarios create --from-file A.pdf --from-file B.pdf --file-key artwork --output proofs.ep
          ep scenarios create --from-csv placements.csv --file-column artwork --output placements.ep
          ep scenarios create --from-image chart.png --from-image map.png --image-key image --filename-key source_file --output image_scenarios.ep
          ep scenarios create --from-json scenarios.json --output scenarios.ep
          ep scenarios create --from-jsonl events.jsonl --filter "not is_preview" --output participants.ep
          ep scenarios create --from-list AI --from-list Climate --field topic --output scenarios.ep
          ep scenarios create --from-csv topics.csv --output -

        \b
        Next:
          ep inspect scenarios.ep
          ep run --survey survey.ep --scenario_list scenarios.ep --model gpt-4o
        """
        source_count = sum(bool(value) for value in (csv_path, xlsx_path, image_paths, file_paths, json_source, jsonl_path, list_values))
        if source_count != 1:
            error(
                "USAGE_ERROR",
                "Provide exactly one source: --from-csv, --from-xlsx, --from-file, --from-image, --from-json, --from-jsonl, or --from-list.",
                exit_code=EXIT_USAGE,
            )

        from edsl.scenarios.sources.csv_source import COLUMN_TYPES, ColumnTypeError

        if column_specs and not csv_path:
            error("USAGE_ERROR", "--column-type requires --from-csv.", exit_code=EXIT_USAGE)
        column_types = {}
        for spec in column_specs:
            column, _, kind = spec.rpartition("=")
            if not column or kind not in COLUMN_TYPES:
                error("USAGE_ERROR", f"Invalid --column-type {spec!r}. Use COLUMN=str, COLUMN=int or COLUMN=float.", exit_code=EXIT_USAGE)
            if column in column_types:
                error("USAGE_ERROR", f"Multiple types requested for CSV column {column!r}.", exit_code=EXIT_USAGE)
            column_types[column] = kind
        if id_field and not file_columns:
            error("USAGE_ERROR", "--id-field requires --file-column.", exit_code=EXIT_USAGE)
        if file_columns and not (csv_path or xlsx_path):
            error("USAGE_ERROR", "--file-column requires --from-csv or --from-xlsx.", exit_code=EXIT_USAGE)
        if file_key is not None and not file_paths:
            error("USAGE_ERROR", "--file-key requires --from-file.", exit_code=EXIT_USAGE)
        attachment_key = "file" if file_key is None else file_key
        if file_paths and (not attachment_key.strip() or not filename_key.strip() or attachment_key == filename_key):
            error("USAGE_ERROR", "The attachment and filename fields must be distinct and nonempty.", exit_code=EXIT_USAGE)

        try:
            from edsl import FileStore, Scenario, ScenarioList

            if csv_path:
                scenarios = ScenarioList.from_source("csv", csv_path, snakify=snakify, validate_rows=True, column_types=column_types)
                source = csv_path
            elif xlsx_path:
                kwargs = {"snakify": snakify}
                if sheet:
                    kwargs["sheet_name"] = sheet
                scenarios = ScenarioList.from_source("excel", xlsx_path, **kwargs)
                source = xlsx_path
            elif jsonl_path:
                if output_path != "-" and Path(jsonl_path).resolve() == Path(output_path).resolve():
                    error("USAGE_ERROR", "Choose an output path different from the JSON Lines input.", exit_code=EXIT_USAGE)
                try:
                    scenarios = ScenarioList.from_jsonl(Path(jsonl_path))
                except ValueError as exc:
                    error("INVALID_JSONL", str(exc), suggestion="Check the reported record in the JSON Lines file.", exit_code=EXIT_USAGE)
                source = jsonl_path
            elif json_source:
                scenarios = ScenarioList.from_list_of_dicts(_load_list_of_dicts(json_source))
                source = json_source
            elif list_values:
                scenarios = ScenarioList.from_list(list_field, list(list_values))
                source = list(list_values)
            else:
                source = list(file_paths or image_paths)
                key = attachment_key if file_paths else image_key
                scenario_items = []
                for path in source:
                    if file_paths:
                        item = Scenario({key: FileStore(path, extracted_text="")})
                    else:
                        item = Scenario.from_file(path, key)
                    item[filename_key] = str(Path(path))
                    scenario_items.append(item)
                scenarios = ScenarioList(scenario_items)

            if file_columns:
                embed_file_columns(scenarios, file_columns, Path(source).resolve().parent, id_field)

            selection = {}
            if filter_expression is not None:
                input_count = len(scenarios)
                scenarios = scenarios.filter(filter_expression)
                selection = {"input_count": input_count, "filtered_out": input_count - len(scenarios)}

            saved = save_edsl_object(scenarios, output_path, object_type="ScenarioList")
            if raw_output_written(saved):
                return
            data = {
                "object_type": "ScenarioList",
                "source": source,
                **selection,
                "scenario_count": len(scenarios),
                "keys": sorted(_scenario_keys(scenarios)),
                "saved": saved,
            }
            if file_paths or file_columns:
                command = ["ep", "scenarios", "files", output_path]
                if id_field:
                    command.extend(["--id-field", id_field])
                data["commands"] = {"files": shlex.join(command)}
            output(data)
        except CSVRecordError as exc:
            report_csv_error(exc, csv_path)
        except ColumnTypeError as exc:
            error("VALIDATION_ERROR", str(exc), suggestion="Check the CSV header, values and requested column types.", exit_code=EXIT_VALIDATION)
        except SystemExit:
            raise
        except Exception as e:
            error(
                "SCENARIOS_CREATE_ERROR",
                str(e),
                suggestion="Check the input data, field names, source files, and output path.",
                exit_code=EXIT_ERROR,
            )

    from .scenario_cross import cross_scenarios
    from .scenario_join import join_scenarios

    scenarios_group.add_command(cross_scenarios)
    scenarios_group.add_command(join_scenarios)

    @scenarios_group.command("transform")
    @click.argument("scenarios_path")
    @click.option("--select", "select_fields", multiple=True, help="Field to keep. Repeat for multiple fields.")
    @click.option("--drop", "drop_fields", multiple=True, help="Field to drop. Repeat for multiple fields.")
    @click.option("--rename", "renames", multiple=True, help="Rename field as OLD=NEW. Repeat for multiple fields.")
    @click.option("--filter", "filter_expression", default=None, help="Filter expression evaluated against scenario fields.")
    @click.option("--sample", "sample_n", default=None, type=int, help="Sample N scenarios.")
    @click.option("--shuffle", is_flag=True, default=False, help="Shuffle scenarios.")
    @click.option("--seed", default=None, help="Seed for sample/shuffle.")
    @click.option("--output", "-o", "output_path", default=None, help="Output .ep package, serialized file, or '-' for raw JSON stdout. Defaults to SCENARIOS_PATH.")
    @click.option("--fresh-package", is_flag=True, help="Write transformed rows to a single-revision .ep file without the source codebook or package history. Requires a separate --output; replaces any archive there.")
    def transform_scenarios(
        scenarios_path: str,
        select_fields: tuple[str, ...],
        drop_fields: tuple[str, ...],
        renames: tuple[str, ...],
        filter_expression: str | None,
        sample_n: int | None,
        shuffle: bool,
        seed: str | None,
        output_path: str | None,
        fresh_package: bool,
    ):
        """Transform an existing ScenarioList.

        \b
        Examples:
          ep scenarios transform scenarios.ep --select topic --select frame --output slim_scenarios.ep
          ep scenarios transform scenarios.ep --filter "frame == 'urgent'" --sample 5 --seed demo
          ep scenarios transform scenarios.ep --rename frame=tone
        """
        try:
            from edsl import ScenarioList

            destination = Path(output_path or scenarios_path)
            if fresh_package:
                source = Path(scenarios_path)
                if not output_path or destination.suffix != ".ep" or (
                    source.exists() and destination.exists() and destination.samefile(source)
                ):
                    error("USAGE_ERROR", "--fresh-package requires a separate .ep output path.", exit_code=EXIT_USAGE)
            scenarios = load_any_object(scenarios_path, preview=fresh_package)
            if not isinstance(scenarios, ScenarioList):
                error("UNSUPPORTED_OBJECT", f"Expected a ScenarioList object, got {type(scenarios).__name__}.", exit_code=EXIT_USAGE)

            if filter_expression:
                scenarios = scenarios.filter(filter_expression)
            if select_fields:
                scenarios = scenarios.select(*select_fields)
            if drop_fields:
                scenarios = scenarios.drop(*drop_fields)
            renames_dict = _parse_renames(renames)
            if renames_dict:
                scenarios = scenarios.rename(renames_dict)
            if shuffle:
                scenarios = scenarios.shuffle(seed=seed)
            if sample_n is not None:
                scenarios = scenarios.sample(sample_n, seed=seed)

            warnings = []
            if fresh_package:
                destination.parent.mkdir(parents=True, exist_ok=True)
                with TemporaryDirectory(dir=destination.parent) as folder:
                    fresh = Path(folder) / destination.name
                    extract = ScenarioList(list(scenarios))
                    saved = save_edsl_object(extract, str(fresh), "ScenarioList", sync_coop=False)
                    fresh.replace(destination)
                saved.update(path=str(destination), history="fresh")
            else:
                retains_history = destination.suffix == ".ep" and destination.exists()
                saved = save_edsl_object(scenarios, str(destination), object_type="ScenarioList")
                if retains_history and (select_fields or drop_fields or filter_expression or sample_n is not None):
                    warnings.append({
                        "code": "PACKAGE_HISTORY_RETAINED",
                        "message": (
                            "Earlier revisions remain in this .ep file and may contain excluded "
                            "rows or fields. For a shareable extract, repeat the transform from "
                            "the original source with --fresh-package and a separate --output. "
                            "Verify the delivered history with 'ep log'."
                        ),
                    })
            if raw_output_written(saved):
                return
            output(
                {
                    "object_type": "ScenarioList",
                    "scenario_count": len(scenarios),
                    "keys": sorted(_scenario_keys(scenarios)),
                    "saved": saved,
                },
                warnings=warnings,
            )
        except SystemExit:
            raise
        except Exception as e:
            error(
                "SCENARIOS_TRANSFORM_ERROR",
                str(e),
                suggestion="Check the ScenarioList path, field names, filter expression, and output path.",
                exit_code=EXIT_ERROR,
            )


def _scenario_keys(scenarios) -> set[str]:
    keys = set()
    for scenario in scenarios:
        keys.update(dict(scenario).keys())
    return keys


def _load_list_of_dicts(value: str) -> list[dict]:
    path = Path(value)
    raw = path.read_text(encoding="utf-8") if path.exists() and path.is_file() else value
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        suggestion = "For a file with one JSON object per line, use --from-jsonl." if e.msg == "Extra data" else None
        error("INVALID_JSON", f"Failed to parse JSON: {e}", suggestion=suggestion, exit_code=EXIT_USAGE)
    if not isinstance(data, list) or not all(isinstance(item, dict) for item in data):
        error("USAGE_ERROR", "Expected a JSON list of objects.", exit_code=EXIT_USAGE)
    return data


def _parse_renames(items: tuple[str, ...]) -> dict[str, str]:
    renames = {}
    for item in items:
        if "=" not in item:
            error("USAGE_ERROR", f"Invalid rename {item!r}; expected OLD=NEW.", exit_code=EXIT_USAGE)
        old_name, new_name = item.split("=", 1)
        renames[old_name] = new_name
    return renames
