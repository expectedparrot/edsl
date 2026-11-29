"""Locate a saved Survey revision from the questions seen in the field."""

from contextlib import ExitStack
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

import click

from edsl.cli_shared import EXIT_USAGE, EXIT_VALIDATION, error, output
from .survey_diff import _open_tree


def _matches(question, fields):
    # Python equates False with 0. Match serialized field values, including
    # nested types and list order, independently of dictionary key order.
    return all(
        key in question and json.dumps(question[key], sort_keys=True) == value
        for key, value in fields.items()
    )


@click.command(
    "find-revisions",
    short_help="Find a saved survey draft by its wording or choices and recover a copy.",
)
@click.argument("survey_path", type=click.Path(exists=True, path_type=Path))
@click.option(
    "--question",
    "criteria",
    required=True,
    multiple=True,
    metavar="JSON",
    help="Exact saved question fields as a JSON object. Repeat for additional clues.",
)
@click.option(
    "--limit",
    type=click.IntRange(min=1),
    default=10,
    show_default=True,
    help="Maximum matching commits to list. All revisions are checked.",
)
@click.option(
    "--output",
    "destination",
    type=click.Path(path_type=Path),
    help="Save the entire uniquely matching survey to a new .ep file.",
)
def find_revisions(survey_path, criteria, limit, destination):
    """Search every commit reachable from the current HEAD, newest first.

    All fields in one --question must occur on the same question. Every clue
    must match within one revision. Ordered choices must match in full.

    \b
    ep surveys find-revisions pilot.ep --question '{"question_text":"Why?"}'
    """
    from edsl.surveys.survey_git import (
        SurveyGitPackage,
        _read_questions_at_ref,
        _export_revision,
    )

    try:
        clues = []
        for criterion in criteria:
            fields = json.loads(criterion)
            if not isinstance(fields, dict) or not fields:
                raise ValueError("Each --question must be a nonempty JSON object.")
            clues.append(
                {
                    key: json.dumps(value, sort_keys=True)
                    for key, value in fields.items()
                }
            )
    except ValueError as exc:
        error(
            "USAGE_ERROR",
            str(exc),
            suggestion='Use --question \'{"question_text":"Why?"}\'.',
            exit_code=EXIT_USAGE,
        )

    if destination and (
        destination.suffix != ".ep"
        or destination.exists()
        or destination.is_symlink()
        or destination.resolve().is_relative_to(survey_path.resolve())
    ):
        error(
            "USAGE_ERROR",
            "Choose a new .ep file outside the source package.",
            exit_code=EXIT_USAGE,
        )

    matches = []
    match_count = 0
    with ExitStack() as stack:
        try:
            tree = _open_tree(survey_path.resolve(), stack)
            commits = SurveyGitPackage(tree).log()
            for entry in commits:
                records = _read_questions_at_ref(tree, entry["commit"])
                questions = [q for q in records if "question_type" in q]
                if all(any(_matches(q, clue) for q in questions) for clue in clues):
                    match_count += 1
                    if len(matches) < limit:
                        matches.append(entry)
        except Exception as exc:
            error(
                "SURVEY_HISTORY_ERROR",
                str(exc),
                suggestion="Check the local Survey package with ep log.",
                exit_code=EXIT_VALIDATION,
            )

        report = {
            "path": str(survey_path),
            "revision_count": len(commits),
            "match_count": match_count,
            "matches": matches,
        }
        if destination:
            if match_count != 1:
                error(
                    "REVISION_NOT_UNIQUE",
                    f"Found {match_count} matching revisions. Export requires exactly one.",
                    suggestion="Check the exact wording and option order, or add another --question clue.",
                    details=[report],
                    exit_code=EXIT_VALIDATION,
                )
            try:
                source_commit = matches[0]["commit"]
                destination.parent.mkdir(parents=True, exist_ok=True)
                with TemporaryDirectory(dir=destination.parent) as staging:
                    snapshot = Path(staging) / destination.name
                    _export_revision(
                        tree, source_commit, Path(staging) / "worktree", snapshot
                    )
                    # Publish the finished archive exclusively, including if another writer won the race.
                    os.link(snapshot, destination)
                report["saved"] = {
                    "path": str(destination),
                    "source_commit": source_commit,
                }
            except Exception as exc:
                error(
                    "SAVE_ERROR", str(exc), suggestion="Choose a new writable .ep path."
                )
    output(report)
