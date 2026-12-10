"""Author recorded live observations alongside a stable participant form."""

from pathlib import Path
from types import SimpleNamespace

import click
from edsl import Survey
from edsl.workflows.observations import validate_live_observation
from .orchestration_author import edit, named


def register_observation_commands(author):
    @author.command("observe")
    @click.option("--step", required=True)
    @click.option(
        "--target",
        multiple=True,
        required=True,
        help="Declared state-read target; repeat for multiple machines.",
    )
    @click.option("--title", required=True)
    @click.option("--text", help="Template using only shared_state and participant.")
    @click.option(
        "--text-file", type=click.Path(exists=True, dir_okay=False, path_type=Path)
    )
    @edit
    def observe(data, step, target, title, text, text_file):
        """Show changing state separately from the frozen decision questions."""
        row = named(data["steps"], step)
        if (text is None) == (text_file is None):
            raise ValueError("Supply exactly one of --text or --text-file")
        if "view_tables" in row["metadata"]:
            raise ValueError("Do not mix frozen and live tables")
        if "live_observation" in row["metadata"]:
            raise ValueError(
                "Live observation is already declared; rebuild with the intended configuration"
            )
        config = {
            "version": 1,
            "targets": list(target),
            "title": title,
            "text": text if text_file is None else text_file.read_text(),
            "submission_policy": "latest_state",
        }
        metadata = {**row["metadata"], "live_observation": config}
        validate_live_observation(
            SimpleNamespace(
                metadata=metadata,
                reads=[
                    SimpleNamespace(target=r["target"]) for r in row.get("reads", [])
                ],
                survey=Survey.from_dict(row["survey"]),
            )
        )
        row["metadata"] = metadata

    def register_table(command_name, live):
        @author.command(command_name)
        @click.option("--step", required=True)
        @click.option("--name", required=True)
        @click.option("--title", required=True)
        @click.option("--target", required=True)
        @click.option(
            "--field", multiple=True, help="VIEW_FIELD=LABEL; repeat for a value table."
        )
        @click.option("--rows", help="Sequence field in the participant view.")
        @click.option(
            "--column",
            multiple=True,
            help="ROW_FIELD=LABEL; use .=LABEL for scalar rows.",
        )
        @click.option("--empty-text", default="No entries", show_default=True)
        @click.option(
            "--collapsed",
            is_flag=True,
            help="Place this table in expandable details below the decision controls.",
        )
        @click.option(
            "--announce-new-rows",
            is_flag=True,
            help="Announce appended rows across decisions sharing this table name; resets do not announce.",
        )
        @edit
        def observe_table(
            data,
            step,
            name,
            title,
            target,
            field,
            rows,
            column,
            empty_text,
            announce_new_rows,
            collapsed,
        ):
            """Add a table projected from declared participant state views."""
            from edsl.workflows.observation_tables import (
                validate_tables,
                validate_table_reads,
            )
            from edsl.sharedstate import step_from_dict

            row = named(data["steps"], step)
            if live:
                config = row["metadata"].get("live_observation")
                if config is None:
                    raise ValueError(
                        "Declare the live observation with author observe first"
                    )
                if "view_tables" in row["metadata"]:
                    raise ValueError("Do not mix frozen and live tables")
            else:
                if "live_observation" in row["metadata"]:
                    raise ValueError("Use observe-table for a live observation")
                config = {
                    "targets": [r["target"] for r in row.get("reads", [])],
                    "tables": row["metadata"].get("view_tables", []),
                }
            if (
                (bool(field) == bool(rows))
                or (field and column)
                or (rows and not column)
            ):
                raise ValueError(
                    "Use repeated --field, or --rows with repeated --column"
                )

            def pairs(values):
                result = []
                for value in values:
                    key, sep, label = value.partition("=")
                    if not sep:
                        raise ValueError("Use FIELD=LABEL")
                    result.append({"field": key, "label": label})
                return result

            spec = {"name": name, "title": title, "target": target}
            if field:
                spec["fields"] = pairs(field)
            else:
                spec.update(rows=rows, columns=pairs(column), empty_text=empty_text)
            if announce_new_rows:
                spec["announce_new_rows"] = True
            if collapsed:
                spec["collapsed"] = True
            tables = [*config.get("tables", []), spec]
            validate_tables(tables, config["targets"])
            from edsl.sharedstate.serialization import reading_definitions

            definitions = {
                resource["name"]: resource["definition"]["definition"]
                for resource in data.get("states", [])
            }
            with reading_definitions(definitions):
                validate_table_reads(
                    tables, [step_from_dict(r) for r in row.get("reads", [])]
                )
            if live:
                config["tables"] = tables
            else:
                row["metadata"]["view_tables"] = tables

    register_table("observe-table", True)
    register_table("view-table", False)

    @author.command("question-display")
    @click.option("--step", required=True)
    @click.option("--question", required=True)
    @click.option(
        "--label",
        required=True,
        help="Short literal browser label; full question text remains available.",
    )
    @click.option("--details-title", default="Instructions", show_default=True)
    @click.option(
        "--collapsed",
        is_flag=True,
        help="Initially collapse the full instructions in the browser.",
    )
    @edit
    def question_display(data, step, question, label, details_title, collapsed):
        """Separate a short control label from its full question instructions."""
        from edsl.workflows.question_presentation import validate_question_presentation

        row = named(data["steps"], step)
        config = dict(row["metadata"].get("question_presentation", {}))
        if question in config:
            raise ValueError("Question display is already declared")
        config[question] = {
            "label": label,
            "details_title": details_title,
            "collapsed": collapsed,
        }
        metadata = {**row["metadata"], "question_presentation": config}
        validate_question_presentation(
            SimpleNamespace(metadata=metadata, survey=Survey.from_dict(row["survey"]))
        )
        row["metadata"] = metadata
