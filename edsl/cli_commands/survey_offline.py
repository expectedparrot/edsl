"""Local offline HTML and session archive interchange."""

from collections import Counter
from pathlib import Path
from shlex import join

import click
from filelock import FileLock

from edsl.cli_shared import (
    EXIT_AUTH,
    EXIT_REMOTE,
    EXIT_USAGE,
    EXIT_VALIDATION,
    error,
    load_any_object,
    output,
    save_edsl_object,
)


def _destination(path, suffix, sources):
    target = path.resolve()
    if path.suffix.lower() != suffix or any(
        target == p.resolve() or p.resolve() in target.parents for p in sources
    ):
        error(
            "USAGE_ERROR",
            f"Choose a separate {suffix} output file.",
            exit_code=EXIT_USAGE,
        )


def _import_preview(paths, destination="responses.ep"):
    # Leave the HTML as a placeholder until the researcher supplies the matching page.
    def argument(path):
        value = str(path)
        return "./" + value if value.startswith("-") else value

    return join(["ep", "surveys", "import-offline", "SURVEY.html", *map(argument, paths),
                 "-o", argument(destination), "--dry-run"])


def archive_record(path, data=None):
    from edsl.surveys.offline.archive import parse_archive, validate_archive_header

    try:
        archive = parse_archive(path, data)
        validate_archive_header(archive)
    except ValueError as exc:
        error("VALIDATION_ERROR", f"Invalid offline archive {path}: {exc}",
              suggestion="Inspect the original backup or re-export it from the field page.",
              exit_code=EXIT_VALIDATION)
    statuses = Counter(s.status for s in archive.sessions)
    return {
        "format": archive.format, "path": str(path), "fieldworker_id": archive.fieldworker_id,
        "schema_version": archive.schema_version, "survey_id": archive.survey_id,
        "survey_version": archive.survey_version, "exported_at": archive.exported_at,
        "session_count": archive.session_count,
        "status_counts": {status: statuses[status] for status in ("completed", "in_progress", "abandoned")},
    }


@click.command("offline-inventory")
@click.argument("archives", nargs=-1, required=True, type=click.Path(exists=True, dir_okay=False, path_type=Path))
def offline_inventory(archives):
    """Count sessions per backup and group files that need the same offline HTML.

    Counts are per file. A session backed up twice appears in both file counts.
    Supply the matching field page to import-offline --dry-run to validate routes
    and deduplicate completed sessions before importing.
    """
    records = [archive_record(path) for path in archives]
    groups = {}
    for record in records:
        key = (record["survey_id"], record["survey_version"], record["schema_version"])
        groups.setdefault(key, []).append(record["path"])
    output({
        "archives": records,
        "snapshot_groups": [
            {"survey_id": sid, "survey_version": version, "schema_version": schema,
             "archives": paths, "dry_run_template": _import_preview(
                 paths, "responses.ep" if len(groups) == 1 else f"responses-{index}.ep"
             )}
            for index, ((sid, version, schema), paths) in enumerate(groups.items(), 1)
        ],
        "validated_against_html": False,
    })


@click.command("export-offline")
@click.argument("survey_path", type=click.Path(exists=True, path_type=Path))
@click.option(
    "-o",
    "--output",
    "destination",
    required=True,
    type=click.Path(dir_okay=False, path_type=Path),
)
@click.option(
    "--survey-id",
    help="Stable project ID for an unlinked survey. Defaults to the package UUID or a new UUID.",
)
@click.option("--title", help="Title displayed to the fieldworker.")
@click.option(
    "--sync",
    is_flag=True,
    help="Register this snapshot with Coopr and embed upload-only access in the HTML.",
)
def export_offline(survey_path, destination, survey_id, title, sync):
    """Write a standalone offline fieldwork application from a local Survey."""
    from .surveys import _load_survey
    from edsl.surveys.offline.pairing import PairingAuthError, PairingError
    from edsl.surveys.offline.renderer import RendererError

    _destination(destination, ".html", [survey_path])
    try:
        survey = _load_survey(str(survey_path), preview=True)
        info = survey.to_offline_html(
            destination,
            survey_id=survey_id,
            title=title or survey.name or survey_path.stem,
            sync=sync,
        )
        output({**info, "saved": {"path": str(destination), "format": "html"}})
    except RendererError as exc:
        error(
            "REMOTE_ERROR",
            str(exc),
            suggestion="Use an EP server serving the pinned offline renderer, or reuse a verified export cache.",
            exit_code=EXIT_REMOTE,
        )
    except PairingAuthError as exc:
        error("AUTH_ERROR", str(exc), exit_code=EXIT_AUTH)
    except PairingError as exc:
        error(
            "REMOTE_ERROR",
            str(exc),
            suggestion="Retry pairing or omit --sync for a local-only file.",
            exit_code=EXIT_REMOTE,
        )
    except ValueError as exc:
        error(
            "VALIDATION_ERROR",
            str(exc),
            suggestion="Use the supported offline question types and settings.",
            exit_code=EXIT_VALIDATION,
        )
    except Exception as exc:
        error("OFFLINE_EXPORT_ERROR", str(exc))


@click.command("offline-archive-schema")
def archive_schema():
    """Return the JSON Schema for portable offline session archives."""
    from edsl.surveys.offline.archive import Archive

    output(Archive.model_json_schema())


def _merge_archives(survey, spec, paths, destination, dry_run):
    from edsl.results import Results
    from edsl.surveys.offline.archive import human_results, read_archive
    from edsl.surveys.offline.snapshot import digest

    current = None
    known = {}
    if destination.exists():
        current = load_any_object(str(destination), preview=True)
        if not isinstance(current, Results) or current.survey != survey:
            raise ValueError(
                "The output must contain Results for this survey snapshot."
            )
        for row in current:
            meta = row.metadata
            if (meta.get("survey_id"), meta.get("survey_version")) != (
                spec["survey_id"],
                spec["survey_version"],
            ):
                raise ValueError(
                    "The existing Results include a different survey identity or version."
                )
            known[meta["session_id"]] = meta["offline_session_sha256"]

    pending = []
    conflicts = set()
    duplicate = unfinished = 0
    invalid = []
    for path in paths:
        try:
            archive = read_archive(path, spec)
        except ValueError as exc:
            invalid.append({"archive": str(path), "message": str(exc)})
            continue
        for session in archive.sessions:
            if session.status != "completed":
                unfinished += 1
                continue
            key = session.session_id
            fingerprint = digest(session.model_dump())
            if key not in known:
                known[key] = fingerprint
                pending.append(session)
            elif known[key] == fingerprint:
                duplicate += 1
            else:
                conflicts.add(key)
    summary = {
        "imported": 0,
        "new": sum(s.session_id not in conflicts for s in pending),
        "duplicates": duplicate,
        "unfinished": unfinished,
        "conflicting_session_ids": sorted(conflicts),
        "invalid_archives": invalid,
        "dry_run": dry_run,
    }
    if invalid or conflicts:
        error(
            "VALIDATION_ERROR",
            "Archive validation failed. No results were written.",
            suggestion="Review the listed archives and conflicting session IDs, then retry.",
            details=[summary],
            exit_code=EXIT_VALIDATION,
        )
    if not dry_run and pending:
        additions = human_results(survey, pending)
        if current is None:
            current = additions
        else:
            current.extend(additions)
        current.git.save(destination, allow_new_commit=True, sync_coop=False)
        summary["imported"] = len(pending)
    return {
        **summary,
        "result_count": len(current) if current is not None else 0,
        "output": str(destination) if current is not None else None,
        "survey_id": spec["survey_id"],
        "survey_version": spec["survey_version"],
    }


@click.command("import-offline")
@click.argument("html", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.argument(
    "archives", nargs=-1, type=click.Path(exists=True, dir_okay=False, path_type=Path)
)
@click.option(
    "-o",
    "--output",
    "destination",
    required=True,
    type=click.Path(dir_okay=False, path_type=Path),
)
@click.option(
    "--dry-run",
    is_flag=True,
    help="Review archive validation and deduplication before writing Results.",
)
def import_offline(html, archives, destination, dry_run):
    """Restore a Survey from HTML, or merge completed archive sessions into local Results.

    With archives, rerun against the same output .ep to add fieldworkers or later interviews.
    """
    from edsl.surveys.offline.snapshot import read_html

    _destination(destination, ".ep", [html, *archives])
    try:
        survey, spec = read_html(html)
        destination.parent.mkdir(parents=True, exist_ok=True)
        target = destination.resolve()
        with FileLock(str(target.with_name("." + target.name + ".lock")), timeout=30):
            if archives:
                output(_merge_archives(survey, spec, archives, destination, dry_run))
            elif dry_run:
                error(
                    "USAGE_ERROR",
                    "--dry-run requires a session archive.",
                    exit_code=EXIT_USAGE,
                )
            elif destination.exists():
                raise ValueError("Choose a new .ep path for the restored Survey.")
            else:
                saved = save_edsl_object(survey, str(destination), sync_coop=False)
                output(
                    {
                        "saved": saved,
                        "survey_id": spec["survey_id"],
                        "survey_version": spec["survey_version"],
                    }
                )
    except (ValueError, KeyError, TypeError, AttributeError, IndexError) as exc:
        error(
            "VALIDATION_ERROR",
            str(exc),
            suggestion="Use the distributed HTML and archives from that version.",
            exit_code=EXIT_VALIDATION,
        )
    except Exception as exc:
        error("OFFLINE_IMPORT_ERROR", str(exc))
