"""Summarize recorded Humanize events against the responses in a saved study."""

import csv
import json
from dataclasses import dataclass, field
from pathlib import Path

import click

from edsl.cli_shared import (
    EXIT_USAGE,
    EXIT_VALIDATION,
    error,
    load_results_object,
    output,
    private_output,
)


@dataclass
class ResponseEvents:
    matching_ids: set[str] = field(default_factory=set)
    has_log: bool = False
    all_complete: bool = True

    @property
    def finding(self):
        if self.matching_ids:
            return "observed"
        if self.has_log and self.all_complete:
            return "no_recorded_event"
        return "inconclusive"


def _response_roster(results, filter_expr, include_partial):
    selected = results.filter(filter_expr) if filter_expr else results
    roster = {}
    for index, row in enumerate(selected, 1):
        traits = row.agent.traits
        response = traits.get("response_uuid")
        status = traits.get("response_status")
        if (
            not isinstance(response, str)
            or not response.strip()
            or status not in ("complete", "in_progress")
        ):
            raise ValueError(
                f"Filtered Results row {index} needs agent.response_uuid and "
                "agent.response_status (complete or in_progress). Use Humanize response Results."
            )
        if (status == "complete" or include_partial) and response not in roster:
            roster[response] = ResponseEvents()
    return roster


def _add_event(record, roster, question, event):
    if not isinstance(record, dict):
        raise ValueError("expected a Humanize event object")
    preview = record.get("is_preview", False)
    if not isinstance(preview, bool):
        raise ValueError("is_preview must be a boolean")
    if preview or record.get("family", "log") != "log":
        return
    response = record.get("response_uuid")
    if not isinstance(response, str) or not response.strip():
        raise ValueError("missing response_uuid for a non-preview event")
    evidence = roster.get(response)
    if evidence is None:
        return
    event_id = record.get("id")
    if not isinstance(event_id, str) or not event_id.strip():
        raise ValueError("missing event id for a selected response")
    if "question_name" not in record or not isinstance(record.get("event_name"), str):
        raise ValueError(
            "expected question_name and event_name on a Humanize log event"
        )
    evidence.has_log = True
    # Session state is attached to each exported event. Inspect every log row,
    # including other questions and repeat downloads, before concluding absence.
    if not record.get("log_session_uuid") or record.get("session_state") != "complete":
        evidence.all_complete = False
    if record["question_name"] == question and record["event_name"] == event:
        evidence.matching_ids.add(event_id)


def _read_events(path, roster, question, event):
    with path.open(encoding="utf-8-sig") as stream:
        for line_number, line in enumerate(stream, 1):
            if line.strip():
                try:
                    _add_event(json.loads(line), roster, question, event)
                except ValueError as exc:
                    raise ValueError(f"{path}, line {line_number}: {exc}") from exc


@click.command(
    "event-summary", short_help="Count respondents with a recorded Humanize event."
)
@click.argument("results_file", type=click.Path(exists=True, path_type=Path))
@click.option(
    "--events",
    multiple=True,
    required=True,
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="Humanize event download in JSON Lines format. Repeat for overlapping files.",
)
@click.option(
    "--question", required=True, help="Exact question name where the event was logged."
)
@click.option("--event", required=True, help="Exact event name passed to ep.log.")
@click.option(
    "--filter",
    "-f",
    "filter_expr",
    help="Additional EDSL Results filter for the response cohort.",
)
@click.option(
    "--include-partial",
    is_flag=True,
    help="Include in-progress responses as well as completed ones.",
)
@click.option(
    "--output",
    "-o",
    "output_path",
    type=click.Path(dir_okay=False, path_type=Path),
    help="Write one row per eligible response UUID to this CSV.",
)
def event_summary(
    results_file, events, question, event, filter_expr, include_partial, output_path
):
    """Count distinct events and responses using locally saved Humanize files.

    Use full event downloads, including events from other questions, so the report
    can assess log completeness. Preview events are excluded. Results define the
    denominator, including eligible responses with no logs.

    \b
    ep results event-summary responses.ep --events events.jsonl --question route_choice --event map_open -o opens.csv
    """
    if output_path:
        target = output_path.resolve()
        if output_path.suffix.lower() != ".csv" or any(
            target.is_relative_to(source.resolve())
            or (target.exists() and target.samefile(source))
            for source in (results_file, *events)
        ):
            error(
                "USAGE_ERROR",
                "Choose a separate CSV outside the inputs.",
                exit_code=EXIT_USAGE,
            )

    try:
        results = load_results_object(str(results_file), sync_coop=False)
        roster = _response_roster(results, filter_expr, include_partial)
        for path in events:
            _read_events(path, roster, question, event)

        counts = {"observed": 0, "no_recorded_event": 0, "inconclusive": 0}
        for evidence in roster.values():
            counts[evidence.finding] += 1
        data = {
            "question": question,
            "event": event,
            "eligible_responses": len(roster),
            "distinct_events": sum(len(e.matching_ids) for e in roster.values()),
            **counts,
            "observed_fraction": counts["observed"] / len(roster) if roster else None,
        }
        if output_path:
            with private_output(output_path) as temp, temp.open(
                "w", newline="", encoding="utf-8"
            ) as stream:
                writer = csv.writer(stream)
                writer.writerow(("response_uuid", "event_count", "finding"))
                for response, evidence in roster.items():
                    writer.writerow(
                        (response, len(evidence.matching_ids), evidence.finding)
                    )
            data["saved"] = {"path": str(output_path), "format": "csv"}
    except Exception as exc:
        error(
            "VALIDATION_ERROR",
            str(exc),
            "Check the Results cohort and supply full Humanize event JSONL downloads.",
            exit_code=EXIT_VALIDATION,
        )
    output(data)
