"""Deterministic exports from ledger projections: tables, claims and an HTML explorer.

EDSL exports (ScenarioList, AgentList) are built by :class:`edsl.knowledge.KnowledgeBase`
from :func:`projection_records`.
"""

from __future__ import annotations

import csv
import io
from pathlib import Path
from typing import Any

from .errors import KnowledgeBaseError
from .ledger import canonical_bytes
from .ledger_api import LedgerDatabase
from .ledger_html import render_ledger_html
from .temporal import instant


def export_ledger(
    database: LedgerDatabase,
    output: str | Path,
    export_format: str,
    *,
    kind: str | None = None,
    include_closed: bool = False,
    valid_at: str | None = None,
    known_at: str | None = None,
) -> Path:
    """Write one deterministic ledger-backed export, optionally at a valid or known time."""
    destination = Path(output).resolve()
    if destination.exists():
        raise KnowledgeBaseError("export_exists", f"Export already exists: {destination}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    if export_format == "matrix-json":
        _require_kind(kind)
        content = canonical_bytes(
            database.matrix(kind, valid_at=valid_at, known_at=known_at)
        ) + b"\n"
    elif export_format == "matrix-csv":
        _require_kind(kind)
        content = _matrix_csv(database, kind, valid_at=valid_at, known_at=known_at).encode()
    elif export_format == "claims-jsonl":
        claims = database.claims(
            kind=kind, include_closed=include_closed, valid_at=valid_at, known_at=known_at
        )
        content = b"".join(canonical_bytes(item) + b"\n" for item in claims)
    elif export_format == "claims-csv":
        content = _claims_csv(
            database.claims(
                kind=kind, include_closed=include_closed, valid_at=valid_at, known_at=known_at
            )
        ).encode()
    elif export_format == "html":
        content = render_ledger_html(
            html_snapshot(database, kind, valid_at=valid_at, known_at=known_at)
        ).encode()
    else:
        raise KnowledgeBaseError("invalid_export_format", f"Unknown ledger export format: {export_format}")
    destination.write_bytes(content)
    return destination


def legacy_matrix(
    database: LedgerDatabase,
    kind: str,
    *,
    valid_at: str | None = None,
    known_at: str | None = None,
) -> dict[str, Any]:
    """Adapt the lossless ledger matrix to EDSL's row-oriented projection contract."""
    projection = database.matrix(kind, valid_at=valid_at, known_at=known_at)
    _check_column_names(projection["questions"])
    everyone = database.entities()
    names = {item["entity_id"]: item["name"] for item in everyone}
    merged_into = {item["entity_id"]: item["merged_into"] for item in everyone}

    def reference(identifier: str) -> dict[str, Any]:
        target = merged_into.get(identifier) or identifier
        return {"entity_id": target, "name": names.get(target, target)}

    rows = []
    for entity in projection["entities"]:
        cells = {}
        for question in projection["questions"]:
            claims = projection["cells"][entity["entity_id"]][question["question_id"]]
            values = [claim["value"] for claim in claims]
            state = "Unasked" if not values else "Answered" if len(values) == 1 else "Contested"
            cell: dict[str, Any] = {
                "state": state,
                "value": values[0] if len(values) == 1 else None,
                "values": values,
            }
            if str(question["value_type"]).startswith("Ref[") and values:
                # One list of referenced entities per claim, so competing claims stay apart.
                cell["claim_references"] = [
                    [reference(item) for item in (value if isinstance(value, list) else [value])]
                    for value in values
                ]
                cell["references"] = [
                    item for group in cell["claim_references"] for item in group
                ]
            cells[question["name"]] = cell
        rows.append({**entity, "cells": cells})
    return {"entity_kind": kind, "questions": projection["questions"], "rows": rows}


def _matrix_csv(
    database: LedgerDatabase,
    kind: str,
    *,
    valid_at: str | None = None,
    known_at: str | None = None,
) -> str:
    matrix = legacy_matrix(database, kind, valid_at=valid_at, known_at=known_at)
    questions = matrix["questions"]
    output = io.StringIO(newline="")
    writer = csv.DictWriter(
        output,
        fieldnames=["entity_id", "entity_name", *(item["name"] for item in questions)],
        lineterminator="\n",
    )
    writer.writeheader()
    for row in matrix["rows"]:
        record: dict[str, Any] = {
            "entity_id": row["entity_id"],
            "entity_name": row["name"],
        }
        for question in questions:
            cell = row["cells"][question["name"]]
            value = cell["value"] if cell["state"] == "Answered" else cell["values"] or None
            record[question["name"]] = _csv_value(value)
        writer.writerow(record)
    return output.getvalue()


def _claims_csv(claims: list[dict[str, Any]]) -> str:
    fields = [
        "claim_id",
        "subject_id",
        "subject_name",
        "kind",
        "question_id",
        "question_name",
        "value",
        "valid_from",
        "confidence",
        "temporal_basis",
        "transaction_id",
        "actor",
        "recorded_at",
        "evidence_ids",
        "reviews",
    ]
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    for claim in claims:
        writer.writerow(
            {
                key: _csv_value(claim[key]) if isinstance(claim[key], dict | list) else claim[key]
                for key in fields
            }
        )
    return output.getvalue()


def _csv_value(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, dict | list):
        return canonical_bytes(value).decode()
    return value


def _require_kind(kind: str | None) -> None:
    if kind is None:
        raise KnowledgeBaseError("export_kind_required", "Matrix exports require a kind")


RESERVED_COLUMNS = frozenset({"entity_id", "entity_name"})


def _check_column_names(questions: list[dict[str, Any]]) -> None:
    """Refuse exports whose question names would overwrite each other."""
    seen: set[str] = set()
    for question in questions:
        name = str(question["name"])
        if name in RESERVED_COLUMNS:
            raise KnowledgeBaseError(
                "ambiguous_export_column",
                f"Question {question['question_id']} is named {name!r}, which exports reserve "
                "for the entity; hide it or define a differently named question",
            )
        if name in seen:
            raise KnowledgeBaseError(
                "ambiguous_export_column",
                f"Two visible {question['subject_kind']} questions are named {name!r}; "
                "hide one before exporting",
            )
        seen.add(name)


def projection_records(matrix: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Map a :func:`legacy_matrix` to one record per entity, plus a codebook.

    An answered cell gives its value, a contested cell the list of competing values,
    an unanswered cell None. References give the referenced entity's name (a list of
    names for cardinality "many"), and competing references give one entry per claim.
    """
    questions = matrix["questions"]
    codebook = {
        "entity_id": "Stable knowledge base entity identifier",
        "entity_name": f"{matrix['entity_kind']} name",
        **{
            str(question["name"]): str(question["definition"].get("label", question["name"]))
            for question in questions
        },
    }
    records = []
    for row in matrix["rows"]:
        record: dict[str, Any] = {
            "entity_id": str(row["entity_id"]),
            "entity_name": str(row["name"]),
        }
        for question in questions:
            cell = row["cells"][question["name"]]
            if cell.get("claim_references"):
                many = question["definition"].get("cardinality", "one") == "many"
                answers = [
                    [item["name"] for item in group] if many else group[0]["name"]
                    for group in cell["claim_references"]
                ]
                record[question["name"]] = answers[0] if len(answers) == 1 else answers
            elif cell["state"] == "Answered":
                record[question["name"]] = cell.get("value", cell.get("values"))
            elif cell["state"] == "Contested":
                record[question["name"]] = cell.get("values", [])
            else:
                record[question["name"]] = None
        records.append(record)
    return records, codebook



def html_snapshot(
    database: LedgerDatabase,
    kind: str | None = None,
    *,
    valid_at: str | None = None,
    known_at: str | None = None,
) -> dict[str, Any]:
    """The data embedded in the HTML explorer: one table per kind, with claim lineage.

    Each cell carries its claims and the evidence behind them (excerpt, source),
    so clicking a value in the explorer shows where it came from. ``valid_at`` and
    ``known_at`` select claims as for :meth:`LedgerDatabase.claims`; with
    ``known_at``, the history tab stops at that time too.
    """
    kinds = database.kinds()
    if kind is not None and kind not in kinds:
        raise KnowledgeBaseError(
            "entity_kind_not_found",
            f"Unknown entity kind {kind!r}; choose from: {', '.join(kinds) or 'none'}",
        )
    selected = [kind] if kind else kinds
    evidence = {item["evidence_id"]: item for item in database.evidence()}
    outcome_cells: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for outcome in database.research_outcomes(kind=kind):
        outcome_cells.setdefault(
            (str(outcome["subject_id"]), str(outcome["question_id"])), []
        ).append(outcome)
    tables = [
        _html_table(database, item, evidence, outcome_cells, valid_at, known_at)
        for item in selected
    ]
    transactions = database.repository.ordered()
    if known_at is not None:
        cutoff = instant(known_at)
        transactions = [t for t in transactions if instant(t.recorded_at) <= cutoff]
    events = []
    for transaction in transactions:
        for operation in transaction.operations:
            events.append(
                {
                    "seq": len(events) + 1,
                    "event_type": operation.type,
                    "actor": transaction.actor,
                    "recorded_at": transaction.recorded_at,
                    "transaction_id": transaction.transaction_id,
                    "operation_id": operation.operation_id,
                    "payload": operation.payload,
                }
            )
    conflicts = database.conflicts()
    return {
        "snapshot_version": "ledger-1.0",
        "generated_at": transactions[-1].recorded_at if transactions else None,
        "overview": {
            "project": database.project(),
            "as_of": {"valid_at": valid_at, "known_at": known_at},
            "entity_kinds": [
                {
                    "kind": item,
                    "entities": len(database.entities(kind=item)),
                    "questions": len(database.questions(kind=item)),
                }
                for item in selected
            ],
        },
        "tables": tables,
        "events": events,
        "review": {
            "claim_proposals": database.proposals(),
            "question_challenges": database.question_challenges(status=None),
            "agent_jobs": [],
        },
        "integrity": {
            "ok": not conflicts,
            "findings": conflicts,
            "transaction_set_digest": database.repository.transaction_set_digest(transactions),
        },
    }


def _html_table(
    database: LedgerDatabase,
    kind: str,
    evidence: dict[str, dict[str, Any]],
    outcome_cells: dict[tuple[str, str], list[dict[str, Any]]],
    valid_at: str | None,
    known_at: str | None,
) -> dict[str, Any]:
    projection = database.matrix(kind, valid_at=valid_at, known_at=known_at)
    _check_column_names(projection["questions"])
    table = legacy_matrix(database, kind, valid_at=valid_at, known_at=known_at)
    rows = {item["entity_id"]: item for item in table["rows"]}
    questions = {item["question_id"]: item for item in projection["questions"]}
    for entity_id, cells in projection["cells"].items():
        for question_id, claims in cells.items():
            question = questions[question_id]
            cell = rows[entity_id]["cells"][question["name"]]
            cell["lineage"] = [
                _html_lineage(claim, evidence.get(evidence_id) if evidence_id else None)
                for claim in claims
                for evidence_id in claim["evidence_ids"] or [None]
            ]
            outcomes = outcome_cells.get((entity_id, question_id), [])
            if not claims and outcomes:
                cell["state"] = "NotFound"
                cell["research"] = outcomes
    return table


def _html_lineage(claim: dict[str, Any], evidence: dict[str, Any] | None) -> dict[str, Any]:
    return {
        **claim,
        "evidence_id": evidence["evidence_id"] if evidence else None,
        "excerpt": evidence["excerpt"] if evidence else None,
        "source": {"title": evidence["title"], "url": evidence["url"]} if evidence else None,
        "provenance": evidence.get("capture", {}) if evidence else {},
        "support": claim["evidence_ids"],
        "review": {"status": "reviewed" if claim["reviews"] else "unreviewed"},
    }
