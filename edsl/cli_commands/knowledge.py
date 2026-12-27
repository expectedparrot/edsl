"""``ep knowledge``: evidence-backed, versioned records of facts about entities."""

from __future__ import annotations

import json
import os
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import click

from edsl.cli_shared import (
    EXIT_ERROR,
    EXIT_NOT_FOUND,
    EXIT_USAGE,
    EXIT_VALIDATION,
    error,
    jsonable,
    output,
)

KNOWLEDGE_ENV = "EP_KNOWLEDGE"
_NOT_FOUND_CODES = {
    "knowledge_not_found",
    "entity_not_found",
    "question_not_found",
    "claim_not_found",
    "evidence_not_found",
    "snapshot_not_found",
}

_EVIDENCE_OPTIONS = [
    click.option("--source-title", required=True, help="Title of the source."),
    click.option(
        "--source-type",
        required=True,
        type=click.Choice(["web", "report", "interview", "personal", "model", "other"]),
        help="Kind of source.",
    ),
    click.option("--url", required=True, help="Where the source is, e.g. a web URL or ep://results/<uuid>."),
    click.option("--retrieved-at", required=True, help="When the source was read (YYYY-MM-DD or ISO timestamp)."),
    click.option("--excerpt", required=True, help="The passage that supports the claim, verbatim."),
    click.option("--published-at", default=None, help="When the source was published, if known."),
    click.option(
        "--snapshot",
        "snapshot_file",
        default=None,
        type=click.Path(exists=True, dir_okay=False),
        help="A copy of the source (saved page, PDF, API response) to keep in the knowledge base.",
    ),
]


def _snapshot(snapshot_file: str | None) -> dict[str, Any]:
    """capture_evidence/record keywords for a --snapshot file."""
    if not snapshot_file:
        return {}
    import mimetypes

    media_type, _ = mimetypes.guess_type(snapshot_file)
    return {"snapshot": Path(snapshot_file).read_bytes(), "snapshot_media_type": media_type}


def _evidence_options(command: Callable) -> Callable:
    for option in reversed(_EVIDENCE_OPTIONS):
        command = option(command)
    return command


def _time_options(command: Callable) -> Callable:
    command = click.option(
        "--known-at",
        default=None,
        help="Show what was recorded by this date: later claims and corrections are ignored.",
    )(command)
    return click.option(
        "--valid-at",
        default=None,
        help="Show what was true at this date or timestamp (or 'now').",
    )(command)


def _current_options(command: Callable) -> Callable:
    """--valid-at defaulting to now, --any-time to turn the date filter off, --known-at."""
    command = _time_options(command)
    return click.option(
        "--any-time",
        is_flag=True,
        help="Ignore claim dates: show every current claim, including ended and future ones.",
    )(command)


def _valid_at(valid_at: str | None, any_time: bool) -> str | None:
    if any_time and valid_at:
        raise ValueError("--any-time and --valid-at cannot be combined")
    return None if any_time else (valid_at or "now")


def _knowledge_path(path: str | None) -> Path:
    if path:
        return Path(path)
    if os.environ.get(KNOWLEDGE_ENV):
        return Path(os.environ[KNOWLEDGE_ENV])
    return Path.cwd()


# .ep files opened by the current command, saved back by _run if it wrote.
_OPEN_ARCHIVES: list[tuple[Any, Path, int]] = []


def _is_archive(path: Path) -> bool:
    return path.suffix == ".ep"


def _open(path: str | None):
    """Open a knowledge base directory, or a .ep file.

    A .ep file is loaded into a temporary directory; if the command writes, the
    result is saved back into the file as a new version when the command succeeds.
    """
    from edsl.knowledge import KnowledgeBase

    target = _knowledge_path(path)
    if _is_archive(target):
        if not target.is_file():
            raise ValueError(f"No such knowledge base file: {target}")
        knowledge = KnowledgeBase.git.load(target, sync_coop=False)
        _OPEN_ARCHIVES.append((knowledge, target, _transaction_count(knowledge)))
        return knowledge
    return KnowledgeBase.open(target)


def _transaction_count(knowledge: Any) -> int:
    return len(knowledge.db.repository.transaction_paths())


def _save_open_archives() -> list[dict[str, Any]]:
    command = click.get_current_context(silent=True)
    message = f"ep knowledge {command.info_name}" if command else "ep knowledge"
    saved = []
    for knowledge, target, before in _OPEN_ARCHIVES:
        if _transaction_count(knowledge) != before:
            result = knowledge.git.save(target, message, sync_coop=False)
            saved.append({"path": str(target), "commit": result.get("commit")})
    return saved


def _value(raw: str) -> Any:
    """Parse a claim value as JSON when it is JSON (12, true, ["a"]), else keep the text."""
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return raw


def _run(action: Callable[[], Any]) -> None:
    from edsl.knowledge import KnowledgeBaseError

    _OPEN_ARCHIVES.clear()
    try:
        result = action()
        saved = _save_open_archives()
        if saved:
            result = {"result": result, "saved": saved} if not isinstance(result, dict) else {**result, "saved": saved}
        output(jsonable(result))
    except SystemExit:
        raise
    except KnowledgeBaseError as e:
        exit_code = EXIT_NOT_FOUND if e.code in _NOT_FOUND_CODES else EXIT_VALIDATION
        error(e.code.upper(), e.message, e.suggestion or "", exit_code=exit_code)
    except (ValueError, TypeError) as e:
        error("KNOWLEDGE_ERROR", str(e), exit_code=EXIT_USAGE)
    except Exception as e:
        error("KNOWLEDGE_ERROR", str(e), exit_code=EXIT_ERROR)


def register(knowledge_group: click.Group) -> None:
    path_option = click.option(
        "--path",
        "-p",
        "path",
        default=None,
        help=(
            f"Knowledge base .ep file or directory. Defaults to ${KNOWLEDGE_ENV}, then the current"
            " directory. Writes to a .ep file are saved as a new version."
        ),
    )
    actor_option = click.option(
        "--actor", default="agent:cli", show_default=True, help="Who is writing, e.g. human:ana."
    )
    key_option = click.option(
        "--idempotency-key",
        default=None,
        help="Stable key for retried writes: a repeat with the same key writes nothing new.",
    )

    @knowledge_group.command("init")
    @click.argument("path")
    @click.option("--name", required=True, help="The knowledge base's name.")
    @actor_option
    def knowledge_init(path, name, actor):
        """Create a knowledge base: a .ep file (e.g. acme.ep), or a directory."""
        from edsl.knowledge import KnowledgeBase

        def action():
            if _is_archive(Path(path)):
                if Path(path).exists():
                    raise ValueError(f"File already exists: {path}")
                knowledge = KnowledgeBase(name, actor=actor)
                knowledge.git.save(Path(path), f"Create {name}", sync_coop=False)
                return {"path": path, "name": knowledge.name, "project_id": knowledge.project_id}
            knowledge = KnowledgeBase(name, path=path, actor=actor)
            return {"path": str(knowledge.path), "name": knowledge.name, "project_id": knowledge.project_id}

        _run(action)

    @knowledge_group.command("from-epiq")
    @click.argument("source")
    @click.argument("path")
    def knowledge_from_epiq(source, path):
        """Copy the Epiq project SOURCE into a new knowledge base at PATH."""
        from edsl.knowledge import KnowledgeBase

        def action():
            knowledge = KnowledgeBase.from_epiq(source, path)
            return {"path": str(knowledge.path), "name": knowledge.name, "counts": knowledge.counts()}

        _run(action)

    @knowledge_group.command("status")
    @path_option
    def knowledge_status(path):
        """Show the knowledge base's name, counts and projection state."""

        def action():
            knowledge = _open(path)
            return {
                "path": str(knowledge.path),
                "name": knowledge.name,
                "project_id": knowledge.project_id,
                "counts": knowledge.counts(),
                "projection": knowledge.status(),
            }

        _run(action)

    @knowledge_group.command("kind")
    @click.argument("kind")
    @path_option
    @actor_option
    @key_option
    def knowledge_kind(kind, path, actor, idempotency_key):
        """Define an entity kind, such as Company or Person."""
        _run(lambda: _open(path).kind(kind, actor=actor, idempotency_key=idempotency_key))

    @knowledge_group.command("entity")
    @click.argument("kind")
    @click.argument("name")
    @click.option("--id", "entity_id", default=None, help="Entity ID to use instead of a generated one.")
    @path_option
    @actor_option
    @key_option
    def knowledge_entity(kind, name, entity_id, path, actor, idempotency_key):
        """Create an entity of KIND called NAME."""
        _run(
            lambda: _open(path).entity(
                kind, name, entity_id=entity_id, actor=actor, idempotency_key=idempotency_key
            )
        )

    @knowledge_group.command("question")
    @click.argument("name")
    @click.option("--for", "kind", required=True, help="The entity kind this field describes.")
    @click.option(
        "--type",
        "value_type",
        required=True,
        help="String, URL, Image, Date, DateTime, Year, Int, Float, Probability, Bool, Json, "
        "Enum[a,b], Quantity[unit], Ref[Kind], ...",
    )
    @click.option("--label", default=None, help="Human-readable label.")
    @click.option("--cardinality", type=click.Choice(["one", "many"]), default=None)
    @path_option
    @actor_option
    @key_option
    def knowledge_question(name, kind, value_type, label, cardinality, path, actor, idempotency_key):
        """Define a typed field NAME for entities of a kind."""
        _run(
            lambda: _open(path).question(
                name,
                kind,
                value_type,
                label=label,
                cardinality=cardinality,
                actor=actor,
                idempotency_key=idempotency_key,
            )
        )

    @knowledge_group.command("record")
    @click.option("--subject", required=True, help="Entity name or ID.")
    @click.option("--question", required=True, help="Question name or ID.")
    @click.option("--value", required=True, help="The value; parsed as JSON when it is JSON.")
    @click.option("--valid-from", required=True, help="When the fact became true.")
    @click.option("--kind", default=None, help="Entity kind, if the subject name is ambiguous.")
    @click.option("--confidence", type=click.Choice(["low", "medium", "high"]), default="medium", show_default=True)
    @_evidence_options
    @path_option
    @actor_option
    @key_option
    def knowledge_record(
        subject, question, value, valid_from, kind, confidence,
        source_title, source_type, url, retrieved_at, excerpt, published_at, snapshot_file,
        path, actor, idempotency_key,
    ):
        """Record evidence and the claim it supports, in one transaction."""
        _run(
            lambda: _open(path).record(
                subject,
                question,
                _value(value),
                kind=kind,
                valid_from=valid_from,
                confidence=confidence,
                source_title=source_title,
                source_type=source_type,
                url=url,
                retrieved_at=retrieved_at,
                excerpt=excerpt,
                published_at=published_at,
                actor=actor,
                idempotency_key=idempotency_key,
                **_snapshot(snapshot_file),
            )
        )

    @knowledge_group.command("supersede")
    @click.argument("claim_id")
    @click.option("--value", required=True, help="The corrected value; parsed as JSON when it is JSON.")
    @click.option("--valid-from", required=True, help="When the corrected fact became true.")
    @click.option("--reason", required=True, help="Why the earlier claim is replaced.")
    @click.option("--confidence", type=click.Choice(["low", "medium", "high"]), default="high", show_default=True)
    @_evidence_options
    @path_option
    @actor_option
    @key_option
    def knowledge_supersede(
        claim_id, value, valid_from, reason, confidence,
        source_title, source_type, url, retrieved_at, excerpt, published_at, snapshot_file,
        path, actor, idempotency_key,
    ):
        """Replace CLAIM_ID with a corrected claim backed by new evidence."""

        def action():
            knowledge = _open(path)
            evidence = knowledge.capture_evidence(
                source_title=source_title,
                source_type=source_type,
                url=url,
                retrieved_at=retrieved_at,
                excerpt=excerpt,
                published_at=published_at,
                actor=actor,
                idempotency_key=f"{idempotency_key}:evidence" if idempotency_key else None,
                **_snapshot(snapshot_file),
            )
            return knowledge.supersede_claim(
                claim_id,
                _value(value),
                valid_from=valid_from,
                evidence_ids=[evidence["evidence_id"]],
                reason=reason,
                confidence=confidence,
                actor=actor,
                idempotency_key=idempotency_key,
            )

        _run(action)

    @knowledge_group.command("snapshot")
    @click.argument("evidence_id")
    @click.option("--output", "-o", "output_path", required=True, help="File to write.")
    @path_option
    def knowledge_snapshot(evidence_id, output_path, path):
        """Write the source copy kept with EVIDENCE_ID (recorded with --snapshot)."""

        def action():
            target = Path(output_path)
            if target.exists():
                raise ValueError(f"File already exists: {target}")
            content = _open(path).snapshot(evidence_id)
            target.write_bytes(content)
            return {"evidence_id": evidence_id, "output": str(target), "bytes": len(content)}

        _run(action)

    @knowledge_group.command("retract")
    @click.argument("claim_id")
    @click.option("--reason", required=True, help="Why the claim is withdrawn.")
    @path_option
    @actor_option
    @key_option
    def knowledge_retract(claim_id, reason, path, actor, idempotency_key):
        """Withdraw CLAIM_ID. It stays in the history."""
        _run(lambda: _open(path).retract_claim(claim_id, reason, actor=actor, idempotency_key=idempotency_key))

    @knowledge_group.command("end")
    @click.argument("claim_id")
    @click.option("--valid-to", required=True, help="When the fact stopped being true.")
    @click.option("--reason", required=True, help="Why it stopped, e.g. 'left the company'.")
    @path_option
    @actor_option
    @key_option
    def knowledge_end(claim_id, valid_to, reason, path, actor, idempotency_key):
        """Record that CLAIM_ID stopped being true. It was true until then."""
        _run(
            lambda: _open(path).end_claim_validity(
                claim_id, valid_to, reason, actor=actor, idempotency_key=idempotency_key
            )
        )

    @knowledge_group.command("entities")
    @click.option("--kind", default=None)
    @path_option
    def knowledge_entities(kind, path):
        """List entities."""
        _run(lambda: {"entities": _open(path).entities(kind=kind)})

    @knowledge_group.command("questions")
    @click.option("--kind", default=None)
    @path_option
    def knowledge_questions(kind, path):
        """List questions (typed fields)."""
        _run(lambda: {"questions": _open(path).questions(kind=kind)})

    @knowledge_group.command("claims")
    @click.option("--kind", default=None)
    @click.option("--question", default=None, help="Question name.")
    @click.option("--include-closed", is_flag=True, help="Include superseded and retracted claims.")
    @_time_options
    @path_option
    def knowledge_claims(kind, question, include_closed, valid_at, known_at, path):
        """List claims with their evidence IDs, valid_to and closure.

        Unfiltered by date unless --valid-at or --known-at is given.
        """
        from edsl.knowledge.knowledge_base import _resolve_time

        _run(
            lambda: {
                "claims": _open(path).claims(
                    kind=kind,
                    question=question,
                    include_closed=include_closed,
                    valid_at=_resolve_time(valid_at),
                    known_at=_resolve_time(known_at),
                )
            }
        )

    @knowledge_group.command("records")
    @click.option("--kind", required=True)
    @_current_options
    @path_option
    def knowledge_records(kind, valid_at, known_at, any_time, path):
        """One row per entity of a kind with the values true now (or at --valid-at).

        Contested fields (several claims valid at once) give lists.
        """

        def action():
            when = _valid_at(valid_at, any_time)
            return {
                "kind": kind,
                "valid_at": when,
                "known_at": known_at,
                "records": _open(path).records(kind, valid_at=when, known_at=known_at),
            }

        _run(action)

    @knowledge_group.command("conflicts")
    @path_option
    def knowledge_conflicts(path):
        """List contested values and other domain conflicts."""
        _run(lambda: {"conflicts": _open(path).conflicts()})

    @knowledge_group.command("doctor")
    @click.option("--rebuild", is_flag=True, help="Rebuild the SQLite projection from the ledger.")
    @path_option
    def knowledge_doctor(rebuild, path):
        """Check the ledger's integrity and the projection's freshness."""
        _run(lambda: _open(path).doctor(rebuild=rebuild))

    @knowledge_group.command("export")
    @click.option(
        "--format",
        "export_format",
        required=True,
        type=click.Choice(
            ["matrix-json", "matrix-csv", "claims-jsonl", "claims-csv", "scenario-list", "agent-list", "html"]
        ),
    )
    @click.option("--output", "-o", "output_path", required=True, help="File to write.")
    @click.option(
        "--kind", default=None, help="Entity kind (required for matrix and EDSL exports; html shows all kinds if omitted)."
    )
    @click.option("--include-closed", is_flag=True)
    @_current_options
    @path_option
    def knowledge_export(export_format, output_path, kind, include_closed, valid_at, known_at, any_time, path):
        """Write a deterministic export, an EDSL ScenarioList/AgentList .ep package,
        or a self-contained HTML explorer.

        EDSL and html exports hold the values true now unless --valid-at or
        --any-time is given. Matrix and claims exports are unfiltered by date unless
        --valid-at is. The html file needs no server: open it in a browser and click
        a value to see the claims and quoted evidence behind it.
        """

        def action():
            knowledge = _open(path)
            if export_format in {"scenario-list", "agent-list"}:
                if not kind:
                    raise ValueError("--kind is required for EDSL exports")
                target = Path(output_path)
                if target.exists():
                    raise ValueError(f"Export already exists: {target}")
                when = _valid_at(valid_at, any_time)
                exported = (
                    knowledge.to_scenario_list(kind, valid_at=when, known_at=known_at)
                    if export_format == "scenario-list"
                    else knowledge.to_agent_list(kind, valid_at=when, known_at=known_at)
                )
                exported.git.save(target)
                written = target
            else:
                written = knowledge.export(
                    output_path,
                    export_format,
                    kind=kind,
                    include_closed=include_closed,
                    valid_at=(
                        _valid_at(valid_at, any_time)
                        if export_format == "html"
                        else None if any_time else valid_at
                    ),
                    known_at=known_at,
                )
            return {"format": export_format, "output": str(written)}

        _run(action)

    @knowledge_group.command("pack")
    @click.argument("archive")
    @click.option("--message", "-m", default="", help="Commit message for this version.")
    @path_option
    def knowledge_pack(archive, message, path):
        """Commit the knowledge base as a new version of the .ep file ARCHIVE (created if missing)."""

        def action():
            # Saving to an existing archive adds a commit to its history.
            result = _open(path).git.save(Path(archive), message, sync_coop=False)
            return {key: result[key] for key in ("status", "path", "commit", "message") if key in result}

        _run(action)

    @knowledge_group.command("unpack")
    @click.argument("archive")
    @click.argument("path")
    @click.option("--ref", default="HEAD", show_default=True, help="Version to unpack: a commit, tag or HEAD~N.")
    def knowledge_unpack(archive, path, ref):
        """Write the knowledge base in the .ep file ARCHIVE, at --ref, to the directory PATH."""

        def action():
            from edsl.knowledge import KnowledgeBase
            from edsl.knowledge.knowledge_base_git import ledger_files

            target = Path(path)
            if target.exists() and any(target.iterdir()):
                raise ValueError(f"{target} is not empty")
            loaded = KnowledgeBase.git.load(archive, ref=ref, sync_coop=False)
            for name in ledger_files(loaded.path):
                destination = target / name
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(loaded.path / name, destination)
            (target / ".gitignore").write_text(".knowledge/\n", encoding="utf-8")
            unpacked = KnowledgeBase.open(target)
            return {"path": str(target), "name": unpacked.name, "commit": loaded.git.commit, "counts": unpacked.counts()}

        _run(action)

    @knowledge_group.command("log")
    @click.argument("archive")
    def knowledge_log(archive):
        """List the versions in the .ep file ARCHIVE."""
        from edsl.knowledge import KnowledgeBase

        _run(lambda: {"versions": KnowledgeBase.git.load(archive, sync_coop=False).git.log()})
