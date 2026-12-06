"""AgentList creation commands for the EDSL CLI."""

from __future__ import annotations

import json
from pathlib import Path

import click

from edsl.cli_shared import EXIT_ERROR, EXIT_USAGE, EXIT_VALIDATION, error, load_any_object, output, package_content_warning, raw_output_written, read_text_or_value, save_edsl_object

from .csv_inspection import CSVRecordError, report_csv_error


def register(agents_group: click.Group) -> None:
    from .agent_quotas import check_quotas, sample_quotas

    agents_group.add_command(check_quotas)
    agents_group.add_command(sample_quotas)

    from .humanize_contacts import check_contacts

    agents_group.add_command(check_contacts)

    from .agent_variants import variants
    agents_group.add_command(variants)

    from . import list_edits

    list_edits.register(agents_group, "AgentList")

    @agents_group.command("show")
    @click.argument("path", type=click.Path(exists=True, dir_okay=False))
    @click.option("--name", help="Exact saved name, including case and leading zeros.")
    @click.option("--index", type=click.IntRange(min=0), help="Zero-based position in the saved panel.")
    def show_agent(path, name, index):
        """Read one stored agent and its position in a local panel."""
        if (name is None) == (index is None):
            error("USAGE_ERROR", "Choose one of --name or --index.",
                  suggestion="Use ep inspect FILE for a panel summary.", exit_code=EXIT_USAGE)
        try:
            agents = load_any_object(path, preview=True)
            if type(agents).__name__ != "AgentList":
                raise ValueError(f"Expected AgentList, got {type(agents).__name__}.")
            if name is not None:
                index = list_edits.named_agent_index(agents, name)
            if index >= len(agents):
                raise ValueError(f"Index {index} is out of bounds for {len(agents)} agents.")
            mismatch = package_content_warning(agents, path)
            output(
                {"index": index, "agent": agents[index].to_dict(add_edsl_version=False)},
                warnings=[mismatch] if mismatch else None,
            )
        except Exception as exc:
            error("VALIDATION_ERROR", str(exc), exit_code=EXIT_VALIDATION)

    @agents_group.command("create")
    @click.option("--from-csv", "csv_path", default=None, type=click.Path(exists=True), help="Import complete CSV records, reading fields as text. Use ep inspect FILE.csv to check the layout. For an Excel source use --from-xlsx to retain numeric cell types.")
    @click.option("--from-xlsx", "xlsx_path", default=None, type=click.Path(exists=True), help="Read Excel cells directly, preserving text IDs, literal codes like NA, and numeric measurements.")
    @click.option("--sheet", default=None, help="Excel sheet name. Use ep inspect FILE.xlsx to see sheets and sample rows.")
    @click.option("--select", "select_fields", multiple=True, help="Import only these source columns. Repeat for multiple traits. The name field is included automatically.")
    @click.option("--name-field", default=None, help="Column to use as Agent.name instead of a trait.")
    @click.option("--excel-name-padding", is_flag=True, help="Read badge names as text using each Excel cell's integer zero mask (e.g. 007 or 07). Requires --from-xlsx and --name-field.")
    @click.option("--require-unique-names", is_flag=True, help="Reject blank or duplicate respondent names before saving. Reports data record numbers and, for Excel, worksheet rows.")
    @click.option("--instructions", default=None, help="Shared instruction string or path to a text file.")
    @click.option("--codebook", default=None, help="Codebook dict JSON string or path supported by AgentList.from_source.")
    @click.option("--check-only", is_flag=True, help="Check the import and report the panel size and traits without creating a file.")
    @click.option("--output", "-o", "output_path", help="Output .ep package or serialized file. Omit with --check-only.")
    def create_agents(
        csv_path: str | None,
        xlsx_path: str | None,
        sheet: str | None,
        name_field: str | None,
        require_unique_names: bool,
        excel_name_padding: bool,
        select_fields: tuple[str, ...],
        instructions: str | None,
        codebook: str | None,
        output_path: str | None,
        check_only: bool,
    ):
        """Import or check a respondent panel from CSV or Excel.

        \b
        Examples:
          ep agents create --from-csv people.csv --output agents.ep
          ep agents create --from-csv people.csv --name-field name --output agents.ep
          ep agents create --from-csv people.csv --name-field badge_id --select district --select shift --output panel.ep
          ep agents create --from-csv people.csv --instructions instructions.txt --output agents.ep
          ep agents create --from-csv people.csv --instructions "Answer as this respondent." --output agents.ep
          ep agents create --from-csv people.csv --codebook '{"age":"Age in years","role":"Current role"}' --output agents.ep
          ep agents create --from-xlsx people.xlsx --sheet Sheet1 --name-field respondent_id --output agents.ep
          ep agents create --from-xlsx people.xlsx --sheet Staff --name-field Badge --require-unique-names --check-only
          ep agents create --from-csv people.csv --output agents.json
          ep agents create --from-csv people.csv --output - > agents.json

        \b
        Next:
          ep inspect agents.ep
          ep run --survey survey.ep --agent_list agents.ep --model gpt-4o
        """
        source_count = sum(bool(value) for value in (csv_path, xlsx_path))
        if source_count != 1:
            error(
                "USAGE_ERROR",
                "Provide exactly one source: --from-csv or --from-xlsx.",
                exit_code=EXIT_USAGE,
            )

        if excel_name_padding and not (xlsx_path and name_field):
            error("USAGE_ERROR", "--excel-name-padding requires --from-xlsx and --name-field.", exit_code=EXIT_USAGE)

        if check_only == (output_path is not None):
            error("USAGE_ERROR", "Choose either --check-only or --output PATH.", exit_code=EXIT_USAGE)

        from edsl.agents.exceptions import AgentImportFieldError

        try:
            from edsl import AgentList

            kwargs = {}
            if select_fields:
                kwargs["select_fields"] = select_fields
            if name_field:
                kwargs["name_field"] = name_field
            if instructions:
                kwargs["instructions"] = read_text_or_value(instructions)
            if codebook:
                kwargs["codebook"] = codebook

            padding_warning = None
            if csv_path:
                agents = AgentList.from_source("csv", csv_path, validate_rows=True, **kwargs)
                source = csv_path
            else:
                if name_field or require_unique_names:
                    # Preserve text identifiers such as "007" and "NA"; an empty cell is missing.
                    kwargs.update(dtype=object, keep_default_na=False, na_values=[""])
                if sheet:
                    kwargs["sheet_name"] = sheet
                agents = AgentList.from_source("excel", xlsx_path, **kwargs)
                check_padding = (
                    require_unique_names and name_field and Path(xlsx_path).suffix.lower() in {".xlsx", ".xlsm"}
                    and any(type(agent.name) in (int, float) for agent in agents)
                )
                if excel_name_padding or check_padding:
                    from .excel_agent_names import read_excel_name_padding

                    padding_warning = read_excel_name_padding(agents, xlsx_path, sheet, name_field, apply=excel_name_padding)
                source = xlsx_path

            if require_unique_names:
                _check_respondent_names(agents, name_field or "name", excel=bool(xlsx_path), padding_warning=padding_warning)

            default_count = sum(agent.instructions.is_default_instruction() for agent in agents)
            summary = {
                "object_type": "AgentList",
                "source": source,
                "agent_count": len(agents),
                "respondent_instructions": {
                    "default_count": default_count,
                    "custom_count": len(agents) - default_count,
                },
                "trait_keys": sorted(_trait_keys(agents)),
            }
            warnings = [padding_warning] if padding_warning else []
            if check_only:
                output({**summary, "check_only": True}, warnings=warnings)
                return

            destination = Path(output_path)
            if not destination.suffix and output_path != "-":
                destination = destination.with_suffix(".ep")
            if select_fields and destination.suffix == ".ep" and destination.exists():
                warnings.append(
                    "This package keeps its existing history. To share only the selected "
                    "source fields, create the AgentList at a new .ep path."
                )
            saved = save_edsl_object(agents, output_path, object_type="AgentList")
            if raw_output_written(saved):
                return
            output({**summary, "saved": saved}, warnings=warnings)
        except AgentImportFieldError as exc:
            error(
                "VALIDATION_ERROR", exc.args[0],
                details=[{"field": exc.field, "record": exc.record, "available_columns": exc.columns}],
                suggestion="Check the source column names passed to --name-field and --select.",
                exit_code=EXIT_VALIDATION,
            )
        except CSVRecordError as exc:
            report_csv_error(exc, csv_path)
        except SystemExit:
            raise
        except Exception as e:
            error(
                "AGENTS_CREATE_ERROR",
                str(e),
                suggestion="Check the input data, column names, and output path.",
                exit_code=EXIT_ERROR,
            )

    @agents_group.command("transform")
    @click.argument("agents_path")
    @click.option("--select", "select_traits", multiple=True, help="Select traits. Add --keep name or --keep instruction to retain those fields.")
    @click.option("--keep", "keep_fields", multiple=True, help="Keep a trait or agent field alongside any selected traits. Repeat for additional fields.")
    @click.option("--drop", "drop_traits", multiple=True, help="Trait to drop. Repeat for multiple traits.")
    @click.option("--rename", "renames", multiple=True, help="Rename trait as OLD=NEW. Repeat for multiple traits.")
    @click.option("--filter", "filter_expression", default=None, help="Filter expression evaluated against agent traits.")
    @click.option("--sample", "sample_n", default=None, type=int, help="Sample N agents.")
    @click.option("--shuffle", is_flag=True, default=False, help="Shuffle agents.")
    @click.option("--seed", default=None, help="Seed for sample/shuffle.")
    @click.option("--add-trait", "add_traits", multiple=True, help="Add trait as NAME=JSON. JSON may be a scalar or list.")
    @click.option("--remove-trait", "remove_traits", multiple=True, help="Trait to remove. Repeat for multiple traits.")
    @click.option("--output", "-o", "output_path", default=None, help="Output .ep package, serialized file, or '-' for raw JSON stdout. Defaults to AGENTS_PATH.")
    def transform_agents(
        agents_path: str,
        select_traits: tuple[str, ...],
        keep_fields: tuple[str, ...],
        drop_traits: tuple[str, ...],
        renames: tuple[str, ...],
        filter_expression: str | None,
        sample_n: int | None,
        shuffle: bool,
        seed: str | None,
        add_traits: tuple[str, ...],
        remove_traits: tuple[str, ...],
        output_path: str | None,
    ):
        """Transform an existing AgentList.

        \b
        Examples:
          ep agents transform agents.ep --keep name --keep instruction --keep role --output interviewers.ep
          ep agents transform agents.ep --select age --select role --output slim_agents.ep
          ep agents transform agents.ep --filter "age >= 30" --sample 10 --seed demo
          ep agents transform agents.ep --rename role=occupation --add-trait cohort='"A"'
        """
        warnings = []
        try:
            from edsl import AgentList

            agents = load_any_object(agents_path)
            if not isinstance(agents, AgentList):
                error("UNSUPPORTED_OBJECT", f"Expected an AgentList object, got {type(agents).__name__}.", exit_code=EXIT_USAGE)

            if filter_expression:
                agents = agents.filter(filter_expression)
            if keep_fields:
                agents = agents.keep(*select_traits, *keep_fields)
            elif select_traits:
                selected = agents.select(*select_traits)
                if any(
                    original.name != result.name or original.instruction != result.instruction
                    for original, result in zip(agents, selected)
                ):
                    warnings.append(
                        "Trait selection removed agent names or reset instructions. To retain them, "
                        "add --keep name --keep instruction to the selection."
                    )
                agents = selected
            if drop_traits:
                agents = agents.drop(*drop_traits)
            for old_name, new_name in _parse_renames(renames).items():
                agents = agents.rename(old_name, new_name)
            for trait_name, value in _parse_json_assignments(add_traits).items():
                agents = agents.add_trait(trait_name, value if isinstance(value, list) else [value] * len(agents))
            for trait_name in remove_traits:
                agents = agents.remove_trait(trait_name)
            if shuffle:
                agents = agents.shuffle(seed=seed)
            if sample_n is not None:
                agents = agents.sample(sample_n, seed=seed)

            saved = save_edsl_object(agents, output_path or agents_path, object_type="AgentList")
            if raw_output_written(saved):
                return
            output(
                {
                    "object_type": "AgentList",
                    "agent_count": len(agents),
                    "trait_keys": sorted(_trait_keys(agents)),
                    "saved": saved,
                },
                warnings=warnings,
            )
        except SystemExit:
            raise
        except Exception as e:
            error(
                "AGENTS_TRANSFORM_ERROR",
                str(e),
                suggestion="Check the AgentList path, trait names, filter expression, and output path.",
                exit_code=EXIT_ERROR,
            )


def _check_respondent_names(agents, field, *, excel=False, padding_warning=None):
    """Validate the identities on the AgentList that will actually be saved."""
    records_by_name = {}
    missing = []
    for record, agent in enumerate(agents, 1):
        name = agent.name
        if name is None or (isinstance(name, str) and not name.strip()):
            missing.append(record)
        else:
            records_by_name.setdefault(name, []).append(record)

    duplicates = [
        {"name": name, "records": records}
        for name, records in records_by_name.items() if len(records) > 1
    ]
    if missing or duplicates:
        detail = {
            "field": field,
            "agent_count": len(agents),
            "record_numbering": "one-based data records, excluding headers",
            "blank_records": missing,
            "duplicate_names": duplicates,
        }
        suggestion = "Correct the listed source records or choose a different --name-field, then retry."
        if padding_warning:
            suggestion = padding_warning
        if excel:
            # The CLI imports row 1 as the header and skips no data rows.
            detail["blank_excel_rows"] = [record + 1 for record in missing]
            for duplicate in duplicates:
                duplicate["excel_rows"] = [record + 1 for record in duplicate["records"]]
        error(
            "VALIDATION_ERROR",
            f"Respondent names from {field!r} include {len(missing)} blank record(s) "
            f"and {len(duplicates)} duplicated name(s).",
            suggestion=suggestion,
            details=[detail],
            exit_code=EXIT_VALIDATION,
        )


def _trait_keys(agents) -> set[str]:
    keys = set()
    for agent in agents:
        keys.update((getattr(agent, "traits", None) or {}).keys())
    return keys


def _parse_renames(items: tuple[str, ...]) -> dict[str, str]:
    renames = {}
    for item in items:
        if "=" not in item:
            error("USAGE_ERROR", f"Invalid rename {item!r}; expected OLD=NEW.", exit_code=EXIT_USAGE)
        old_name, new_name = item.split("=", 1)
        renames[old_name] = new_name
    return renames


def _parse_json_assignments(items: tuple[str, ...]) -> dict[str, object]:
    assignments = {}
    for item in items:
        if "=" not in item:
            error("USAGE_ERROR", f"Invalid assignment {item!r}; expected NAME=JSON.", exit_code=EXIT_USAGE)
        key, raw_value = item.split("=", 1)
        try:
            assignments[key] = json.loads(raw_value)
        except json.JSONDecodeError:
            assignments[key] = raw_value
    return assignments
