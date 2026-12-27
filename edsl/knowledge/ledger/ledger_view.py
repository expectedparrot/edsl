"""Read models over the disposable projection of a knowledge base ledger."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable
from typing import Any

from .ledger import LedgerRepository
from .ledger_projection import LedgerProjector
from .temporal import instant


def _decode(value: str | None) -> Any:
    return None if value is None else json.loads(value)


class LedgerView:
    """JSON-ready, lossless reads backed by a catch-up projection."""

    def __init__(self, repository: LedgerRepository) -> None:
        self.repository = repository
        self.projector = LedgerProjector(repository)

    def _connect(self) -> sqlite3.Connection:
        self.projector.build()
        connection = sqlite3.connect(self.projector.path)
        connection.row_factory = sqlite3.Row
        return connection

    def project(self) -> dict[str, Any]:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT project_id,name,format_version FROM projected_project"
            ).fetchone()
        return dict(row)

    def kinds(self) -> list[str]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT kind FROM projected_entity_kinds ORDER BY kind"
            ).fetchall()
        return [str(row["kind"]) for row in rows]

    def entities(self, *, kind: str | None = None) -> list[dict[str, Any]]:
        query = """
            SELECT e.entity_id,e.kind,e.name,e.attributes_json,e.role,e.identity_json,
                   CASE WHEN state.entity_id IS NULL THEN 1 ELSE state.visible END AS visible,
                   COALESCE(state.conflicted,0) AS visibility_conflicted
            FROM projected_entities e
            LEFT JOIN projected_entity_visibility_state state USING(entity_id)
        """
        parameters: tuple[str, ...] = ()
        if kind is not None:
            query += " WHERE e.kind=?"
            parameters = (kind,)
        query += " ORDER BY e.kind,e.name_key,e.entity_id"
        with self._connect() as connection:
            rows = connection.execute(query, parameters).fetchall()
            aliases: dict[str, list[str]] = {}
            for alias in connection.execute(
                "SELECT entity_id,alias FROM projected_entity_aliases ORDER BY alias_key"
            ):
                aliases.setdefault(str(alias["entity_id"]), []).append(str(alias["alias"]))
            merged_into = self._merge_targets(connection)
        return [
            {
                "entity_id": row["entity_id"],
                "kind": row["kind"],
                "name": row["name"],
                "aliases": aliases.get(str(row["entity_id"]), []),
                "merged_into": merged_into.get(str(row["entity_id"])),
                "attributes": _decode(row["attributes_json"]),
                "role": row["role"],
                "identity": _decode(row["identity_json"]),
                "visible": None if row["visible"] is None else bool(row["visible"]),
                "visibility_conflicted": bool(row["visibility_conflicted"]),
            }
            for row in rows
        ]

    @staticmethod
    def _merge_targets(connection: sqlite3.Connection) -> dict[str, str]:
        """entity_id -> the entity it was finally merged into.

        An entity merged into more than one destination (a recorded conflict) is left
        unresolved, as is anything merged into it, until the conflict is settled.
        """
        edges: dict[str, set[str]] = {}
        for row in connection.execute(
            "SELECT source_entity_id,destination_entity_id FROM projected_entity_merge_edges"
        ):
            edges.setdefault(str(row[0]), set()).add(str(row[1]))
        resolved: dict[str, str] = {}
        for source in edges:
            current, seen = source, {source}
            while current in edges:
                destinations = edges[current]
                if len(destinations) != 1:
                    current = ""
                    break
                (current,) = destinations
                if current in seen:  # cycles are rejected on write; be defensive
                    current = ""
                    break
                seen.add(current)
            if current:
                resolved[source] = current
        return resolved

    def questions(self, *, kind: str | None = None) -> list[dict[str, Any]]:
        query = """
            SELECT q.question_id,q.name,q.subject_kind,q.value_type,q.definition_json,
                   CASE WHEN state.question_id IS NULL THEN 1 ELSE state.visible END AS visible,
                   COALESCE(state.conflicted,0) AS visibility_conflicted
            FROM projected_questions q
            LEFT JOIN projected_question_visibility_state state USING(question_id)
        """
        parameters: tuple[str, ...] = ()
        if kind is not None:
            query += " WHERE q.subject_kind=?"
            parameters = (kind,)
        query += " ORDER BY q.subject_kind,q.name,q.question_id"
        with self._connect() as connection:
            rows = connection.execute(query, parameters).fetchall()
        return [
            {
                "question_id": row["question_id"],
                "name": row["name"],
                "subject_kind": row["subject_kind"],
                "value_type": row["value_type"],
                "definition": _decode(row["definition_json"]),
                "visible": None if row["visible"] is None else bool(row["visible"]),
                "visibility_conflicted": bool(row["visibility_conflicted"]),
            }
            for row in rows
        ]

    def evidence(self, *, evidence_ids: Iterable[str] | None = None) -> list[dict[str, Any]]:
        identifiers = sorted(set(evidence_ids or ()))
        query = """
            SELECT evidence_id,source_id,url,source_type,title,retrieved_at,published_at,
                   excerpt,content_hash,locator_json,source_entity_id,capture_json
            FROM projected_evidence
        """
        parameters: tuple[str, ...] = ()
        if identifiers:
            placeholders = ",".join("?" for _ in identifiers)
            query += f" WHERE evidence_id IN ({placeholders})"
            parameters = tuple(identifiers)
        query += " ORDER BY retrieved_at,evidence_id"
        with self._connect() as connection:
            rows = connection.execute(query, parameters).fetchall()
        return [
            {
                "evidence_id": row["evidence_id"],
                "source_id": row["source_id"],
                "url": row["url"],
                "source_type": row["source_type"],
                "title": row["title"],
                "retrieved_at": row["retrieved_at"],
                "published_at": row["published_at"],
                "excerpt": row["excerpt"],
                "content_hash": row["content_hash"],
                "locator": _decode(row["locator_json"]),
                "source_entity_id": row["source_entity_id"],
                "capture": _decode(row["capture_json"]),
            }
            for row in rows
        ]

    def claims(
        self,
        *,
        kind: str | None = None,
        question: str | None = None,
        include_closed: bool = False,
        valid_at: str | None = None,
        known_at: str | None = None,
    ) -> list[dict[str, Any]]:
        """Claims, optionally as true at ``valid_at`` and as known at ``known_at``.

        ``valid_at`` keeps claims whose ``valid_from`` is on or before it and whose
        ``valid_to`` (set by ``claim.validity_end``), if any, is after it.
        ``known_at`` replays only transactions recorded on or before it: later
        claims, supports, reviews, closures and validity ends are left out, so a
        claim superseded afterwards is shown as it was then.
        """
        valid_cutoff = None if valid_at is None else instant(valid_at)
        known_cutoff = None if known_at is None else instant(known_at)
        query = """
            SELECT c.claim_id,c.subject_id,e.name AS subject_name,e.kind,
                   c.question_id,q.name AS question_name,c.value_json,c.valid_from,
                   c.confidence,c.temporal_basis,c.epistemic_status,c.estimate_json,
                   c.transaction_id,t.actor,t.recorded_at
            FROM projected_claims c
            JOIN projected_entities e ON e.entity_id=c.subject_id
            JOIN projected_questions q ON q.question_id=c.question_id
            JOIN ledger_transactions t ON t.transaction_id=c.transaction_id
        """
        clauses: list[str] = []
        parameters: list[str] = []
        if kind is not None:
            clauses.append("e.kind=?")
            parameters.append(kind)
        if question is not None:
            clauses.append("(q.question_id=? OR q.name=?)")
            parameters.extend((question, question))
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY e.kind,e.name_key,q.name,c.valid_from,c.claim_id"
        with self._connect() as connection:
            rows = [
                row
                for row in connection.execute(query, parameters).fetchall()
                if known_cutoff is None or instant(row["recorded_at"]) <= known_cutoff
            ]
            candidate_ids = [str(row["claim_id"]) for row in rows]
            closures = self._closures(connection, candidate_ids, known_cutoff)
            ends = self._validity_ends(connection, candidate_ids, known_cutoff)
            kept = []
            for row in rows:
                claim_id = str(row["claim_id"])
                if claim_id in closures and not include_closed:
                    continue
                valid_to = ends.get(claim_id)
                if valid_cutoff is not None and (
                    instant(row["valid_from"]) > valid_cutoff
                    or (valid_to is not None and instant(valid_to) <= valid_cutoff)
                ):
                    continue
                kept.append(row)
            claim_ids = [str(row["claim_id"]) for row in kept]
            supports = self._supports(connection, claim_ids, known_cutoff)
            reviews = self._reviews(connection, claim_ids, known_cutoff)
        return [
            {
                "claim_id": row["claim_id"],
                "subject_id": row["subject_id"],
                "subject_name": row["subject_name"],
                "kind": row["kind"],
                "question_id": row["question_id"],
                "question_name": row["question_name"],
                "value": _decode(row["value_json"]),
                "valid_from": row["valid_from"],
                "valid_to": ends.get(str(row["claim_id"])),
                "closed": closures.get(str(row["claim_id"])),
                "confidence": row["confidence"],
                "temporal_basis": row["temporal_basis"],
                "epistemic_status": row["epistemic_status"],
                "estimate": _decode(row["estimate_json"]),
                "transaction_id": row["transaction_id"],
                "actor": row["actor"],
                "recorded_at": row["recorded_at"],
                "evidence_ids": supports.get(str(row["claim_id"]), []),
                "reviews": reviews.get(str(row["claim_id"]), []),
            }
            for row in kept
        ]

    @staticmethod
    def _closures(
        connection: sqlite3.Connection, claim_ids: list[str], known_cutoff: str | None
    ) -> dict[str, str]:
        """claim_id -> 'superseded' or 'retracted', for closures known by the cutoff."""
        if not claim_ids:
            return {}
        placeholders = ",".join("?" for _ in claim_ids)
        rows = connection.execute(
            "SELECT closure.claim_id,closure.closure_type,t.recorded_at "
            "FROM projected_claim_closures closure "
            "JOIN ledger_transactions t ON t.transaction_id=closure.transaction_id "
            f"WHERE closure.claim_id IN ({placeholders}) ORDER BY t.ordinal",
            claim_ids,
        ).fetchall()
        result: dict[str, str] = {}
        for row in rows:
            if known_cutoff is None or instant(row["recorded_at"]) <= known_cutoff:
                result.setdefault(str(row["claim_id"]), str(row["closure_type"]))
        return result

    @staticmethod
    def _validity_ends(
        connection: sqlite3.Connection, claim_ids: list[str], known_cutoff: str | None
    ) -> dict[str, str]:
        """claim_id -> the earliest valid_to known by the cutoff."""
        if not claim_ids:
            return {}
        placeholders = ",".join("?" for _ in claim_ids)
        rows = connection.execute(
            "SELECT ending.claim_id,ending.valid_to,t.recorded_at "
            "FROM projected_claim_validity_ends ending "
            "JOIN ledger_transactions t ON t.transaction_id=ending.transaction_id "
            f"WHERE ending.claim_id IN ({placeholders})",
            claim_ids,
        ).fetchall()
        result: dict[str, str] = {}
        for row in rows:
            if known_cutoff is not None and instant(row["recorded_at"]) > known_cutoff:
                continue
            claim_id, valid_to = str(row["claim_id"]), str(row["valid_to"])
            if claim_id not in result or instant(valid_to) < instant(result[claim_id]):
                result[claim_id] = valid_to
        return result

    def matrix(
        self, kind: str, *, valid_at: str | None = None, known_at: str | None = None
    ) -> dict[str, Any]:
        """Current claims per entity and question; see :meth:`claims` for the cutoffs.

        With ``known_at``, entities and questions created after it are left out.
        Names, merges and visibility always reflect the whole ledger. An entity merged
        into another is not listed; its claims appear under the entity it was merged into.
        """
        all_entities = self.entities(kind=kind)
        merged_into = {
            item["entity_id"]: item["merged_into"] for item in all_entities if item["merged_into"]
        }
        entities = [
            item for item in all_entities if item["visible"] is True and not item["merged_into"]
        ]
        questions = [item for item in self.questions(kind=kind) if item["visible"] is True]
        if known_at is not None:
            created = self._created_at(known_at)
            entities = [item for item in entities if item["entity_id"] in created]
            questions = [item for item in questions if item["question_id"] in created]
        claims = self.claims(kind=kind, valid_at=valid_at, known_at=known_at)
        cells: dict[str, dict[str, list[dict[str, Any]]]] = {
            item["entity_id"]: {question["question_id"]: [] for question in questions}
            for item in entities
        }
        for claim in claims:
            # Claims about a merged duplicate count for the entity it was merged into.
            subject_id = merged_into.get(claim["subject_id"], claim["subject_id"])
            if subject_id in cells and claim["question_id"] in cells[subject_id]:
                cells[subject_id][claim["question_id"]].append(claim)
        return {
            "kind": kind,
            "entities": entities,
            "questions": questions,
            "cells": cells,
        }

    def _created_at(self, known_at: str) -> set[str]:
        """IDs of entities and questions created on or before ``known_at``."""
        cutoff = instant(known_at)
        query = """
            SELECT e.entity_id AS object_id,t.recorded_at FROM projected_entities e
            JOIN ledger_operations o ON o.operation_id=e.created_operation_id
            JOIN ledger_transactions t ON t.transaction_id=o.transaction_id
            UNION ALL
            SELECT q.question_id,t.recorded_at FROM projected_questions q
            JOIN ledger_operations o ON o.operation_id=q.created_operation_id
            JOIN ledger_transactions t ON t.transaction_id=o.transaction_id
        """
        with self._connect() as connection:
            rows = connection.execute(query).fetchall()
        return {str(row["object_id"]) for row in rows if instant(row["recorded_at"]) <= cutoff}

    def conflicts(self, *, conflict_type: str | None = None) -> list[dict[str, Any]]:
        query = """
            SELECT conflict_id,conflict_type,object_ids_json,detail_json
            FROM projected_conflicts
        """
        parameters: tuple[str, ...] = ()
        if conflict_type is not None:
            query += " WHERE conflict_type=?"
            parameters = (conflict_type,)
        query += " ORDER BY conflict_type,conflict_id"
        with self._connect() as connection:
            rows = connection.execute(query, parameters).fetchall()
            competing = (
                competing_value_conflicts(connection)
                if conflict_type in (None, "competing_values")
                else []
            )
        stored = [
            {
                "conflict_id": row["conflict_id"],
                "conflict_type": row["conflict_type"],
                "object_ids": _decode(row["object_ids_json"]),
                "detail": _decode(row["detail_json"]),
            }
            for row in rows
        ]
        return sorted(
            stored + competing, key=lambda item: (item["conflict_type"], item["conflict_id"])
        )

    def question_challenges(
        self, *, question: str | None = None, status: str | None = None
    ) -> list[dict[str, Any]]:
        query = """
            SELECT challenge.challenge_id,challenge.question_id,q.name AS question_name,
                   challenge.problem,challenge.explanation,challenge.example_entity_id,
                   entity.name AS example_entity_name,challenge.evidence_ids_json,
                   challenge.proposed_replacement_json
            FROM projected_question_challenges challenge
            JOIN projected_questions q ON q.question_id=challenge.question_id
            LEFT JOIN projected_entities entity
              ON entity.entity_id=challenge.example_entity_id
        """
        parameters: list[str] = []
        if question is not None:
            query += " WHERE (challenge.question_id=? OR q.name=?)"
            parameters.extend((question, question))
        query += " ORDER BY challenge.challenge_id"
        with self._connect() as connection:
            rows = connection.execute(query, parameters).fetchall()
            resolution_rows: dict[str, list[tuple[str, str]]] = {}
            for resolution in connection.execute(
                """SELECT challenge_id,status,resolution
                   FROM projected_question_challenge_resolutions
                   ORDER BY challenge_id,resolution_id"""
            ):
                resolution_rows.setdefault(str(resolution["challenge_id"]), []).append(
                    (str(resolution["status"]), str(resolution["resolution"]))
                )
            resolutions: dict[str, dict[str, Any]] = {}
            for challenge_id, resolution_items in resolution_rows.items():
                decisions = sorted(set(resolution_items))
                resolutions[challenge_id] = (
                    {
                        "status": decisions[0][0],
                        "resolution": decisions[0][1],
                        "resolution_conflicted": False,
                    }
                    if len(decisions) == 1
                    else {
                        "status": "open",
                        "resolution": None,
                        "resolution_conflicted": True,
                    }
                )
        items = [
            {
                "challenge_id": row["challenge_id"],
                "question_id": row["question_id"],
                "question_name": row["question_name"],
                "problem": row["problem"],
                "explanation": row["explanation"],
                "example_entity_id": row["example_entity_id"],
                "example_entity_name": row["example_entity_name"],
                "evidence_ids": _decode(row["evidence_ids_json"]),
                "proposed_replacement": _decode(row["proposed_replacement_json"]),
                **resolutions.get(
                    str(row["challenge_id"]),
                    {
                        "status": "open",
                        "resolution": None,
                        "resolution_conflicted": False,
                    },
                ),
            }
            for row in rows
        ]
        return [item for item in items if status is None or item["status"] == status]

    def research_outcomes(self, *, kind: str | None = None) -> list[dict[str, Any]]:
        query = """
            SELECT outcome.outcome_id,outcome.subject_id,entity.name AS subject_name,
                   entity.kind,outcome.question_id,question.name AS question_name,
                   outcome.query,outcome.notes,outcome.transaction_id
            FROM projected_research_outcomes outcome
            JOIN projected_entities entity ON entity.entity_id=outcome.subject_id
            JOIN projected_questions question ON question.question_id=outcome.question_id
        """
        parameters: tuple[str, ...] = ()
        if kind is not None:
            query += " WHERE entity.kind=?"
            parameters = (kind,)
        query += " ORDER BY entity.name_key,question.name,outcome.outcome_id"
        with self._connect() as connection:
            rows = connection.execute(query, parameters).fetchall()
        return [dict(row) for row in rows]

    def derivations(self) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                """SELECT derivation_id,claim_id,operation,parameters_json,transaction_id
                   FROM projected_derivations ORDER BY derivation_id"""
            ).fetchall()
            inputs: dict[str, dict[str, list[str]]] = {}
            for row in connection.execute(
                """SELECT derivation_id,input_claim_id,role FROM projected_derivation_inputs
                   ORDER BY derivation_id,role,ordinal"""
            ):
                inputs.setdefault(str(row["derivation_id"]), {}).setdefault(
                    str(row["role"]), []
                ).append(str(row["input_claim_id"]))
        return [
            {
                "derivation_id": row["derivation_id"],
                "claim_id": row["claim_id"],
                "operation": row["operation"],
                "parameters": _decode(row["parameters_json"]),
                "inputs": inputs.get(str(row["derivation_id"]), {}),
                "transaction_id": row["transaction_id"],
            }
            for row in rows
        ]

    def proposals(self) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                """SELECT proposal_id,proposal_type,document_json,request_digest,transaction_id
                   FROM projected_proposals ORDER BY proposal_id"""
            ).fetchall()
            reviews: dict[str, list[dict[str, Any]]] = {}
            for row in connection.execute(
                """SELECT review_id,proposal_id,decision,reason,accepted_operation_ids_json,
                          transaction_id
                   FROM projected_proposal_reviews ORDER BY proposal_id,review_id"""
            ):
                reviews.setdefault(str(row["proposal_id"]), []).append(
                    {
                        "review_id": row["review_id"],
                        "decision": row["decision"],
                        "reason": row["reason"],
                        "accepted_operation_ids": _decode(row["accepted_operation_ids_json"]),
                        "transaction_id": row["transaction_id"],
                    }
                )
        return [
            {
                "proposal_id": row["proposal_id"],
                "proposal_type": row["proposal_type"],
                "document": _decode(row["document_json"]),
                "request_digest": row["request_digest"],
                "transaction_id": row["transaction_id"],
                "reviews": reviews.get(str(row["proposal_id"]), []),
            }
            for row in rows
        ]

    def source_bundles(self) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                """SELECT bundle_id,job_id,request_json,bundle_json,transaction_id
                   FROM projected_source_bundles ORDER BY bundle_id"""
            ).fetchall()
        return [
            {
                "bundle_id": row["bundle_id"],
                "job_id": row["job_id"],
                "request": _decode(row["request_json"]),
                "bundle": _decode(row["bundle_json"]),
                "transaction_id": row["transaction_id"],
            }
            for row in rows
        ]

    def notebooks(self, *, session_id: str | None = None) -> list[dict[str, Any]]:
        query = """SELECT session_id,objective,scope_json,status,summary,
                          started_transaction_id,closed_transaction_id
                   FROM projected_notebook_sessions"""
        parameters: tuple[str, ...] = ()
        if session_id is not None:
            query += " WHERE session_id=?"
            parameters = (session_id,)
        query += " ORDER BY session_id"
        with self._connect() as connection:
            sessions = connection.execute(query, parameters).fetchall()
            entries: dict[str, list[dict[str, Any]]] = {}
            for row in connection.execute(
                """SELECT entry_id,session_id,entry_type,content_json,transaction_id
                   FROM projected_notebook_entries ORDER BY session_id,entry_id"""
            ):
                entries.setdefault(str(row["session_id"]), []).append(
                    {
                        "entry_id": row["entry_id"],
                        "entry_type": row["entry_type"],
                        "content": _decode(row["content_json"]),
                        "transaction_id": row["transaction_id"],
                    }
                )
        return [
            {
                "session_id": row["session_id"],
                "objective": row["objective"],
                "scope": _decode(row["scope_json"]),
                "status": row["status"],
                "summary": row["summary"],
                "started_transaction_id": row["started_transaction_id"],
                "closed_transaction_id": row["closed_transaction_id"],
                "entries": entries.get(str(row["session_id"]), []),
            }
            for row in sessions
        ]

    def reports(self) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                """SELECT report_id,report_type,parameters_json,input_transaction_ids_json,
                          content_digest,transaction_id
                   FROM projected_reports ORDER BY report_id"""
            ).fetchall()
        return [
            {
                "report_id": row["report_id"],
                "report_type": row["report_type"],
                "parameters": _decode(row["parameters_json"]),
                "input_transaction_ids": _decode(row["input_transaction_ids_json"]),
                "content_digest": row["content_digest"],
                "transaction_id": row["transaction_id"],
            }
            for row in rows
        ]

    @staticmethod
    def _supports(
        connection: sqlite3.Connection,
        claim_ids: list[str],
        known_cutoff: str | None = None,
    ) -> dict[str, list[str]]:
        if not claim_ids:
            return {}
        placeholders = ",".join("?" for _ in claim_ids)
        rows = connection.execute(
            "SELECT support.claim_id,support.evidence_id,t.recorded_at "
            "FROM projected_claim_supports support "
            "JOIN ledger_transactions t ON t.transaction_id=support.transaction_id "
            f"WHERE support.claim_id IN ({placeholders}) "
            "ORDER BY support.claim_id,support.evidence_id",
            claim_ids,
        ).fetchall()
        result: dict[str, list[str]] = {}
        for row in rows:
            if known_cutoff is not None and instant(row["recorded_at"]) > known_cutoff:
                continue
            evidence = result.setdefault(str(row["claim_id"]), [])
            identifier = str(row["evidence_id"])
            if identifier not in evidence:
                evidence.append(identifier)
        return result

    @staticmethod
    def _reviews(
        connection: sqlite3.Connection,
        claim_ids: list[str],
        known_cutoff: str | None = None,
    ) -> dict[str, list[dict[str, Any]]]:
        if not claim_ids:
            return {}
        placeholders = ",".join("?" for _ in claim_ids)
        rows = connection.execute(
            "SELECT review.review_id,review.claim_id,review.decision,review.reason,"
            "review.transaction_id,t.recorded_at "
            "FROM projected_claim_reviews review "
            "JOIN ledger_transactions t ON t.transaction_id=review.transaction_id "
            f"WHERE review.claim_id IN ({placeholders}) "
            "ORDER BY review.claim_id,review.review_id",
            claim_ids,
        ).fetchall()
        result: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            if known_cutoff is not None and instant(row["recorded_at"]) > known_cutoff:
                continue
            result.setdefault(str(row["claim_id"]), []).append(
                {
                    "review_id": row["review_id"],
                    "decision": row["decision"],
                    "reason": row["reason"],
                    "transaction_id": row["transaction_id"],
                }
            )
        return result


def competing_value_conflicts(connection: sqlite3.Connection) -> list[dict[str, Any]]:
    """Open claims on one entity and question whose values differ while both are valid.

    Computed from the current claims on every read rather than stored, so ending,
    superseding or retracting a claim clears the conflict. Claims about a merged
    duplicate count for the entity it was merged into. Agreeing claims (the same
    value from several sources) are not a conflict.
    """
    merged_into = LedgerView._merge_targets(connection)
    ends: dict[str, str] = {}
    for row in connection.execute("SELECT claim_id,valid_to FROM projected_claim_validity_ends"):
        claim_id, valid_to = str(row[0]), instant(str(row[1]))
        if claim_id not in ends or valid_to < ends[claim_id]:
            ends[claim_id] = valid_to
    groups: dict[tuple[str, str], list[tuple[str, str, str | None, str]]] = {}
    for row in connection.execute(
        "SELECT claim_id,subject_id,question_id,value_json,valid_from "
        "FROM projected_active_claims ORDER BY claim_id"
    ):
        claim_id = str(row[0])
        subject_id = merged_into.get(str(row[1]), str(row[1]))
        value = json.loads(str(row[3]))
        canonical = json.dumps(
            sorted(value, key=json.dumps) if isinstance(value, list) else value,
            sort_keys=True,
        )
        groups.setdefault((subject_id, str(row[2])), []).append(
            (claim_id, instant(str(row[4])), ends.get(claim_id), canonical)
        )
    conflicts = []
    for (subject_id, question_id), claims in sorted(groups.items()):
        if len({claim[3] for claim in claims}) < 2:
            continue
        involved: set[str] = set()
        for index, (first, first_from, first_to, first_value) in enumerate(claims):
            for second, second_from, second_to, second_value in claims[index + 1 :]:
                overlaps = (first_to is None or second_from < first_to) and (
                    second_to is None or first_from < second_to
                )
                if overlaps and first_value != second_value:
                    involved.update((first, second))
        if involved:
            object_ids = sorted(involved)
            conflicts.append(
                {
                    "conflict_id": "competing_values:" + ",".join(object_ids),
                    "conflict_type": "competing_values",
                    "object_ids": object_ids,
                    "detail": {"subject_id": subject_id, "question_id": question_id},
                }
            )
    return conflicts
