"""SQLite persistence for workflow instances, work items, events, and outbox."""

from __future__ import annotations

from datetime import datetime, timedelta
from collections import defaultdict
from functools import lru_cache
import json
from pathlib import Path
import sqlite3
from typing import Any, Iterable, Mapping
from uuid import uuid4

from edsl._data_contracts import canonical_data, definition_fingerprint


def _now() -> str:
    from .rehearsal_clock import now

    return now().isoformat()


@lru_cache(maxsize=8)
def _definition_fingerprint(encoded: str) -> str:
    """Reuse validation only for identical serialized definitions, never identity."""
    return definition_fingerprint(json.loads(encoded))


@lru_cache(maxsize=8)
def _upgraded_workflow_fingerprint(encoded: str) -> str:
    """Compare older inline documents with the current shared-definition form."""
    from .definition import HumanWorkflow

    return definition_fingerprint(
        HumanWorkflow.from_dict(json.loads(encoded)).to_dict()
    )


class SQLiteWorkflowStore:
    def __init__(self, path: str | Path):
        self.path = str(path)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    @staticmethod
    def read_recorded_item(
        path, instance_id, step_name, participant_id, *, include_observation_state=False
    ):
        """Read the stored render and committed answers together without initializing a run."""
        from contextlib import closing

        uri = Path(path).resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as db:
            row = db.execute(
                """SELECT i.status, r.survey, s.answers, r.shared_state FROM workflow_items AS i
                   LEFT JOIN workflow_item_renders AS r ON r.work_item_id = i.id
                   LEFT JOIN workflow_submissions AS s ON s.work_item_id = i.id
                   WHERE i.instance_id = ? AND i.step_name = ? AND i.participant_id = ?""",
                (instance_id, step_name, participant_id),
            ).fetchone()
            history = []
            observation = None
            deadline = None
            if db.execute(
                "SELECT 1 FROM sqlite_master WHERE name = 'workflow_deadlines'"
            ).fetchone():
                recorded = db.execute(
                    "SELECT d.due_at, d.config, a.kind FROM workflow_items i "
                    "JOIN workflow_deadlines d ON d.work_item_id = i.id "
                    "LEFT JOIN workflow_deadline_actions a ON a.work_item_id = i.id "
                    "WHERE i.instance_id = ? AND i.step_name = ? AND i.participant_id = ?",
                    (instance_id, step_name, participant_id),
                ).fetchone()
                if recorded:
                    deadline = {
                        "due_at": recorded[0],
                        "on_expiry": json.loads(recorded[1])["on_expiry"],
                        "expiry_action": recorded[2],
                    }
            if db.execute(
                "SELECT 1 FROM sqlite_master WHERE name = 'workflow_submission_observations'"
            ).fetchone():
                recorded = db.execute(
                    "SELECT o.id, o.display, o.shared_state FROM workflow_submission_observations s "
                    "JOIN workflow_live_observations o ON o.id = s.observation_id "
                    "JOIN workflow_items i ON i.id = s.work_item_id "
                    "WHERE i.instance_id = ? AND i.step_name = ? AND i.participant_id = ?",
                    (instance_id, step_name, participant_id),
                ).fetchone()
                if recorded:
                    observation = {
                        "id": recorded[0],
                        **json.loads(recorded[1]),
                    }
                    if include_observation_state:
                        observation["shared_state"] = json.loads(recorded[2])
            if db.execute(
                "SELECT 1 FROM sqlite_master WHERE name = 'workflow_item_history'"
            ).fetchone():
                recorded = db.execute(
                    "SELECT h.history FROM workflow_item_history h JOIN workflow_items i "
                    "ON i.id = h.work_item_id WHERE i.instance_id = ? "
                    "AND i.step_name = ? AND i.participant_id = ?",
                    (instance_id, step_name, participant_id),
                ).fetchone()
                history = json.loads(recorded[0]) if recorded else []
        if row is None:
            return None
        status, survey, answers, shared_state = row
        return {
            "status": status,
            "survey": json.loads(survey) if survey is not None else None,
            "answers": json.loads(answers) if answers is not None else None,
            "participant_history": history,
            "shared_state": (
                json.loads(shared_state) if shared_state is not None else None
            ),
            **({"observation": observation} if observation is not None else {}),
            **({"deadline": deadline} if deadline is not None else {}),
            **(
                {"response_source": "timeout"}
                if deadline is not None and deadline["expiry_action"] == "answer"
                else {}
            ),
        }

    def connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout = 30000")
        return connection

    def _initialize(self) -> None:
        with self.connect() as db:
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS workflow_instances (
                    id TEXT PRIMARY KEY, definition TEXT NOT NULL,
                    status TEXT NOT NULL, created_at TEXT NOT NULL, completed_at TEXT
                );
                CREATE TABLE IF NOT EXISTS workflow_participants (
                    instance_id TEXT NOT NULL, participant_id TEXT NOT NULL,
                    agent TEXT NOT NULL,
                    PRIMARY KEY (instance_id, participant_id)
                );
                CREATE TABLE IF NOT EXISTS workflow_items (
                    id TEXT PRIMARY KEY, instance_id TEXT NOT NULL,
                    step_name TEXT NOT NULL, participant_id TEXT NOT NULL,
                    status TEXT NOT NULL, created_at TEXT NOT NULL,
                    opened_at TEXT, completed_at TEXT,
                    UNIQUE(instance_id, step_name, participant_id)
                );
                CREATE TABLE IF NOT EXISTS workflow_submissions (
                    id TEXT PRIMARY KEY, work_item_id TEXT NOT NULL UNIQUE,
                    idempotency_key TEXT NOT NULL UNIQUE, answers TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS workflow_events (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                    instance_id TEXT NOT NULL, kind TEXT NOT NULL,
                    payload TEXT NOT NULL, created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS workflow_outbox (
                    id TEXT PRIMARY KEY, work_item_id TEXT NOT NULL UNIQUE,
                    status TEXT NOT NULL, payload TEXT NOT NULL, created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS workflow_outbox_claims (
                    outbox_id TEXT PRIMARY KEY, token TEXT NOT NULL,
                    claimed_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS workflow_external_tasks (
                    provider TEXT NOT NULL, work_item_id TEXT NOT NULL,
                    resource_id TEXT NOT NULL UNIQUE, delivery_id TEXT,
                    status TEXT NOT NULL, created_at TEXT NOT NULL,
                    completed_at TEXT,
                    PRIMARY KEY(provider, work_item_id)
                );
                CREATE TABLE IF NOT EXISTS workflow_item_renders (
                    work_item_id TEXT PRIMARY KEY, survey TEXT NOT NULL,
                    shared_state TEXT NOT NULL, state_versions TEXT NOT NULL,
                    rendered_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS workflow_item_history (
                    work_item_id TEXT PRIMARY KEY, history TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS workflow_item_stems (
                    work_item_id TEXT PRIMARY KEY, stems TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS workflow_live_observations (
                    id TEXT PRIMARY KEY, work_item_id TEXT NOT NULL,
                    display TEXT NOT NULL, shared_state TEXT NOT NULL,
                    state_versions TEXT NOT NULL, observed_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS workflow_submission_observations (
                    work_item_id TEXT PRIMARY KEY, observation_id TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS workflow_clock_starts (
                    instance_id TEXT NOT NULL, step_name TEXT NOT NULL,
                    started_at TEXT NOT NULL,
                    PRIMARY KEY(instance_id, step_name)
                );
                CREATE TABLE IF NOT EXISTS workflow_deadlines (
                    work_item_id TEXT PRIMARY KEY, due_at TEXT NOT NULL,
                    config TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS workflow_releases (
                    work_item_id TEXT PRIMARY KEY, ready_at TEXT NOT NULL,
                    config TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS workflow_releases_ready
                    ON workflow_releases(ready_at);
                CREATE INDEX IF NOT EXISTS workflow_deadlines_due
                    ON workflow_deadlines(due_at);
                CREATE TABLE IF NOT EXISTS workflow_deadline_actions (
                    work_item_id TEXT PRIMARY KEY, kind TEXT NOT NULL,
                    recorded_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS workflow_attempts (
                    id TEXT PRIMARY KEY, work_item_id TEXT NOT NULL,
                    attempt_number INTEGER NOT NULL, status TEXT NOT NULL,
                    lease_expires_at TEXT NOT NULL, error_kind TEXT,
                    error_message TEXT, started_at TEXT NOT NULL, finished_at TEXT,
                    UNIQUE(work_item_id, attempt_number)
                );
                CREATE TABLE IF NOT EXISTS workflow_executor_resolutions (
                    work_item_id TEXT PRIMARY KEY, kind TEXT NOT NULL,
                    options TEXT NOT NULL, resolved_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS workflow_model_resolutions (
                    work_item_id TEXT PRIMARY KEY, definition TEXT NOT NULL,
                    definition_hash TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS workflow_instance_contracts (
                    instance_id TEXT PRIMARY KEY, definition_hash TEXT NOT NULL,
                    random_seed TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS workflow_submission_intents (
                    work_item_id TEXT PRIMARY KEY, idempotency_key TEXT NOT NULL UNIQUE,
                    answers TEXT NOT NULL, attempt_id TEXT, created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS workflow_effects (
                    work_item_id TEXT NOT NULL, position INTEGER NOT NULL,
                    operation TEXT NOT NULL, applied INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY(work_item_id, position)
                );
                CREATE TABLE IF NOT EXISTS workflow_pause_checks (
                    instance_id TEXT NOT NULL, rule_name TEXT NOT NULL,
                    matched INTEGER NOT NULL, evidence TEXT NOT NULL,
                    PRIMARY KEY(instance_id, rule_name)
                );
                """
            )

    def create_instance(
        self,
        instance_id: str,
        definition: Mapping[str, Any],
        participants: Iterable[tuple[str, Mapping[str, Any]]],
        *,
        random_seed: str | int | None = None,
        assignments: Iterable[tuple[str, str]] = (),
    ) -> None:
        now = self.now()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                "INSERT INTO workflow_instances VALUES (?, ?, 'running', ?, NULL)",
                (instance_id, canonical_data(dict(definition)), now),
            )
            for participant_id, agent in participants:
                db.execute(
                    "INSERT INTO workflow_participants VALUES (?, ?, ?)",
                    (instance_id, participant_id, canonical_data(dict(agent))),
                )
            for step_name, participant_id in assignments:
                db.execute(
                    "INSERT INTO workflow_items VALUES (?, ?, ?, ?, 'blocked', ?, NULL, NULL)",
                    (str(uuid4()), instance_id, step_name, participant_id, self.now()),
                )
            db.execute(
                "INSERT INTO workflow_instance_contracts VALUES (?, ?, ?)",
                (
                    instance_id,
                    definition_fingerprint(definition),
                    canonical_data(instance_id if random_seed is None else random_seed),
                ),
            )
            self._event(db, instance_id, "workflow.started", {})
            db.commit()

    def assert_definition(
        self, instance_id: str, definition: Mapping[str, Any]
    ) -> None:
        self.assert_encoded_definition(instance_id, canonical_data(definition))

    def assert_encoded_definition(self, instance_id: str, expected: str) -> None:
        """Check the live database against an already serialized definition."""
        encoded, stored = self._checked_definition(instance_id)
        fingerprint = _definition_fingerprint(expected)
        if stored != fingerprint:
            if json.loads(expected).get("version") == 5 and json.loads(encoded).get(
                "version"
            ) in {1, 2, 3, 4}:
                if _upgraded_workflow_fingerprint(encoded) == fingerprint:
                    return
            raise ValueError(
                "workflow definition changed; start a new instance or explicitly migrate the stored definition"
            )

    def definition(self, instance_id: str) -> dict[str, Any]:
        """Return the pinned workflow definition after verifying its fingerprint."""
        encoded, _ = self._checked_definition(instance_id)
        return json.loads(encoded)

    def _checked_definition(self, instance_id: str) -> tuple[str, str]:
        # Read both values every time, including changes made by other processes.
        # Only the expensive hash computation is cached, keyed by exact content.
        rows = self.rows(
            "SELECT instances.definition, contracts.definition_hash "
            "FROM workflow_instances AS instances "
            "LEFT JOIN workflow_instance_contracts AS contracts "
            "ON contracts.instance_id = instances.id WHERE instances.id = ?",
            (instance_id,),
        )
        if not rows:
            raise KeyError(f"unknown workflow instance {instance_id!r}")
        encoded = rows[0]["definition"]
        stored = _definition_fingerprint(encoded)
        if (
            rows[0]["definition_hash"] is not None
            and rows[0]["definition_hash"] != stored
        ):
            raise ValueError(
                "persisted workflow definition does not match its fingerprint"
            )
        return encoded, stored

    def random_seed(self, instance_id: str) -> str | int:
        rows = self.rows(
            "SELECT random_seed FROM workflow_instance_contracts WHERE instance_id = ?",
            (instance_id,),
        )
        return json.loads(rows[0]["random_seed"]) if rows else instance_id

    def create_item(self, instance_id: str, step_name: str, participant_id: str) -> str:
        item_id = str(uuid4())
        with self.connect() as db:
            db.execute(
                "INSERT INTO workflow_items VALUES (?, ?, ?, ?, 'blocked', ?, NULL, NULL)",
                (item_id, instance_id, step_name, participant_id, self.now()),
            )
        return item_id

    def rows(self, query: str, parameters: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
        with self.connect() as db:
            return db.execute(query, parameters).fetchall()

    def items(
        self, instance_id: str, *, step_name: str | None = None
    ) -> list[sqlite3.Row]:
        query = "SELECT * FROM workflow_items WHERE instance_id = ?"
        params: tuple[Any, ...] = (instance_id,)
        if step_name is not None:
            query += " AND step_name = ?"
            params += (step_name,)
        return self.rows(query + " ORDER BY created_at, id", params)

    def item(self, item_id: str) -> sqlite3.Row:
        rows = self.rows("SELECT * FROM workflow_items WHERE id = ?", (item_id,))
        if not rows:
            raise KeyError(f"unknown work item {item_id!r}")
        return rows[0]

    def participant(self, instance_id: str, participant_id: str) -> dict[str, Any]:
        rows = self.rows(
            "SELECT agent FROM workflow_participants WHERE instance_id = ? AND participant_id = ?",
            (instance_id, participant_id),
        )
        if not rows:
            raise KeyError(f"unknown participant {participant_id!r}")
        return json.loads(rows[0]["agent"])

    def record_executor(
        self, work_item_id: str, kind: str, options: Mapping[str, Any]
    ) -> None:
        encoded = canonical_data(dict(options))
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                "INSERT INTO workflow_executor_resolutions VALUES (?, ?, ?, ?) "
                "ON CONFLICT(work_item_id) DO NOTHING",
                (work_item_id, kind, encoded, self.now()),
            )
            saved = db.execute(
                "SELECT kind, options FROM workflow_executor_resolutions WHERE work_item_id = ?",
                (work_item_id,),
            ).fetchone()
            if (
                saved["kind"] != kind
                or canonical_data(json.loads(saved["options"])) != encoded
            ):
                raise ValueError(
                    "work item executor changed after its first resolution"
                )
            db.commit()

    def executor(self, work_item_id: str) -> dict[str, Any] | None:
        rows = self.rows(
            "SELECT * FROM workflow_executor_resolutions WHERE work_item_id = ?",
            (work_item_id,),
        )
        return (
            None
            if not rows
            else {"kind": rows[0]["kind"], "options": json.loads(rows[0]["options"])}
        )

    def record_model(self, work_item_id: str, definition: Mapping[str, Any]) -> None:
        """Pin the concrete EDSL model, independently of executor routing policy."""
        fingerprint = definition_fingerprint(definition)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                "INSERT INTO workflow_model_resolutions VALUES (?, ?, ?) ON CONFLICT(work_item_id) DO NOTHING",
                (work_item_id, canonical_data(dict(definition)), fingerprint),
            )
            saved = db.execute(
                "SELECT definition_hash FROM workflow_model_resolutions WHERE work_item_id = ?",
                (work_item_id,),
            ).fetchone()
            if saved["definition_hash"] != fingerprint:
                raise ValueError("work item model changed after its first resolution")
            db.commit()

    def model(self, work_item_id: str) -> dict[str, Any] | None:
        rows = self.rows(
            "SELECT definition FROM workflow_model_resolutions WHERE work_item_id = ?",
            (work_item_id,),
        )
        return json.loads(rows[0]["definition"]) if rows else None

    def make_ready(self, item_id: str, *, deadline=None) -> bool:
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            item = db.execute(
                "SELECT * FROM workflow_items WHERE id = ?", (item_id,)
            ).fetchone()
            if item is None or item["status"] not in (
                "blocked",
                "ready",
                "in_progress",
            ):
                db.rollback()
                return False
            if deadline is not None:
                anchor = deadline.get("anchor_step")
                if anchor is None:
                    db.execute(
                        "INSERT OR IGNORE INTO workflow_clock_starts VALUES (?, ?, ?)",
                        (item["instance_id"], item["step_name"], self.now()),
                    )
                    started = db.execute(
                        "SELECT started_at FROM workflow_clock_starts WHERE instance_id = ? AND step_name = ?",
                        (item["instance_id"], item["step_name"]),
                    ).fetchone()["started_at"]
                else:
                    rows = db.execute(
                        "SELECT status, completed_at FROM workflow_items WHERE instance_id = ? AND step_name = ?",
                        (item["instance_id"], anchor),
                    ).fetchall()
                    if not rows or any(
                        row["status"] not in ("completed", "skipped", "superseded")
                        or row["completed_at"] is None
                        for row in rows
                    ):
                        raise ValueError("Deadline anchor has not settled")
                    started = max(row["completed_at"] for row in rows)
                due = (
                    datetime.fromisoformat(started)
                    + timedelta(seconds=deadline["seconds"])
                ).isoformat()
                db.execute(
                    "INSERT OR IGNORE INTO workflow_deadlines VALUES (?, ?, ?)",
                    (item_id, due, json.dumps(deadline, allow_nan=False)),
                )
            db.execute(
                "UPDATE workflow_items SET status = 'ready' WHERE id = ?", (item_id,)
            )
            payload = {
                "instance_id": item["instance_id"],
                "step_name": item["step_name"],
                "participant_id": item["participant_id"],
            }
            db.execute(
                """
                INSERT INTO workflow_outbox VALUES (?, ?, 'pending', ?, ?)
                ON CONFLICT(work_item_id) DO UPDATE SET
                    status = 'pending', payload = excluded.payload,
                    created_at = excluded.created_at
                """,
                (str(uuid4()), item_id, json.dumps(payload), self.now()),
            )
            self._event(
                db,
                item["instance_id"],
                "work_item.ready",
                {"work_item_id": item_id, **payload},
            )
            db.commit()
            return True

    def skip(
        self,
        item_id: str,
        *,
        reason: str,
        superseded: bool = False,
        deadline_expired: bool = False,
    ) -> bool:
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            item = db.execute(
                "SELECT * FROM workflow_items WHERE id = ?", (item_id,)
            ).fetchone()
            if item is None or item["status"] not in (
                "blocked",
                "ready",
                "in_progress",
            ):
                db.rollback()
                return False
            if deadline_expired:
                deadline = db.execute(
                    "SELECT due_at, config FROM workflow_deadlines WHERE work_item_id = ?",
                    (item_id,),
                ).fetchone()
                if (
                    deadline is None
                    or deadline["due_at"] > self.now()
                    or json.loads(deadline["config"])["on_expiry"] != "skip"
                ):
                    db.rollback()
                    return False
                self._record_deadline_action(db, item, "skip")
            db.execute(
                "UPDATE workflow_items SET status = ?, completed_at = ? WHERE id = ?",
                ("superseded" if superseded else "skipped", self.now(), item_id),
            )
            db.execute(
                "UPDATE workflow_outbox SET status = 'cancelled' WHERE work_item_id = ? AND status = 'pending'",
                (item_id,),
            )
            self._event(
                db,
                item["instance_id"],
                "work_item.superseded" if superseded else "work_item.skipped",
                {
                    "work_item_id": item_id,
                    "step_name": item["step_name"],
                    "participant_id": item["participant_id"],
                    "reason": reason,
                },
            )
            db.commit()
            return True

    @staticmethod
    def now():
        """UTC ISO time; host adapters may override this per store instance.

        All journal timestamps, deadlines and lease decisions use this clock.
        The default retains the context-local rehearsal clock.
        """
        return _now()

    def release_ready(self, item_id, config):
        """Pin the absolute release once dependencies settle; return whether due."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            saved = db.execute(
                "SELECT ready_at FROM workflow_releases WHERE work_item_id = ?",
                (item_id,),
            ).fetchone()
            if saved:
                return saved["ready_at"] <= self.now()
            item = db.execute(
                "SELECT instance_id FROM workflow_items WHERE id = ?", (item_id,)
            ).fetchone()
            anchor = db.execute(
                "SELECT status, completed_at FROM workflow_items WHERE instance_id = ? AND step_name = ?",
                (item["instance_id"], config["anchor_step"]),
            ).fetchall()
            if not anchor or any(
                row["status"] not in {"completed", "skipped", "superseded"}
                or row["completed_at"] is None
                for row in anchor
            ):
                raise ValueError("Release anchor has not settled")
            start = max(row["completed_at"] for row in anchor)
            ready_at = (
                datetime.fromisoformat(start) + timedelta(seconds=config["seconds"])
            ).isoformat()
            db.execute(
                "INSERT INTO workflow_releases VALUES (?, ?, ?)",
                (item_id, ready_at, json.dumps(config, allow_nan=False)),
            )
            self._event(
                db,
                item["instance_id"],
                "work_item.release_scheduled",
                {"work_item_id": item_id, "ready_at": ready_at},
            )
            db.commit()
            return ready_at <= self.now()

    def waiting_releases(self, instance_id, *, due=False):
        return self.rows(
            "SELECT i.id, i.participant_id, r.ready_at FROM workflow_items i "
            "JOIN workflow_releases r ON r.work_item_id = i.id "
            "WHERE i.instance_id = ? AND i.status = 'blocked' "
            + ("AND r.ready_at <= ? " if due else "")
            + "ORDER BY r.ready_at, i.id",
            (instance_id, self.now()) if due else (instance_id,),
        )

    def deadline(self, item_id):
        rows = self.rows(
            "SELECT * FROM workflow_deadlines WHERE work_item_id = ?", (item_id,)
        )
        return (
            {"due_at": rows[0]["due_at"], **json.loads(rows[0]["config"])}
            if rows
            else None
        )

    def deadline_action(self, item_id):
        rows = self.rows(
            "SELECT kind FROM workflow_deadline_actions WHERE work_item_id = ?",
            (item_id,),
        )
        return rows[0]["kind"] if rows else None

    def due_items(self, instance_id):
        return self.rows(
            "SELECT i.* FROM workflow_items i JOIN workflow_deadlines d ON d.work_item_id = i.id "
            "WHERE i.instance_id = ? AND d.due_at <= ? AND i.status IN ('ready', 'in_progress') "
            "ORDER BY d.due_at, i.id",
            (instance_id, self.now()),
        )

    def _record_deadline_action(self, db, item, kind):
        db.execute(
            "INSERT INTO workflow_deadline_actions VALUES (?, ?, ?)",
            (item["id"], kind, self.now()),
        )
        db.execute(
            "UPDATE workflow_attempts SET status = 'abandoned', error_kind = 'deadline_expired', finished_at = ? "
            "WHERE work_item_id = ? AND status = 'running'",
            (self.now(), item["id"]),
        )
        self._event(
            db,
            item["instance_id"],
            "work_item.deadline_expired",
            {"work_item_id": item["id"], "action": kind},
        )

    def step_answers(self, instance_id: str, step_name: str) -> list[dict[str, Any]]:
        return [
            json.loads(row["answers"])
            for row in self.rows(
                """
                SELECT submissions.answers
                FROM workflow_submissions AS submissions
                JOIN workflow_items AS items ON items.id = submissions.work_item_id
                WHERE items.instance_id = ? AND items.step_name = ?
                ORDER BY submissions.created_at
                """,
                (instance_id, step_name),
            )
        ]

    def render_history(self, instance_id: str) -> tuple[dict, dict]:
        """Read completed-step answers and participant submissions in one snapshot.

        Answers retain submission order; participant submissions retain item
        order. Callers must apply the consuming participant's visibility rules.
        """
        by_step = defaultdict(list)
        for row in self.rows(
            "SELECT items.step_name, items.participant_id, items.status, "
            "submissions.answers, submissions.created_at AS submitted_at "
            "FROM workflow_items AS items LEFT JOIN workflow_submissions AS submissions "
            "ON submissions.work_item_id = items.id WHERE items.instance_id = ? "
            "ORDER BY items.created_at, items.id",
            (instance_id,),
        ):
            by_step[row["step_name"]].append(row)
        answers, submissions = {}, {}
        for name, items in by_step.items():
            if not all(
                item["status"] in ("completed", "skipped", "superseded")
                for item in items
            ):
                continue
            submitted = [
                (item, json.loads(item["answers"]))
                for item in items
                if item["answers"] is not None
            ]
            answers[name] = [
                answer
                for item, answer in sorted(
                    submitted, key=lambda pair: pair[0]["submitted_at"]
                )
            ]
            submissions[name] = [
                {"participant_id": item["participant_id"], "answers": dict(answer)}
                for item, answer in submitted
            ]
        return answers, submissions

    def participant_history(self, instance_id, participant_id, selections):
        """Project only selected, committed experiences belonging to this recipient.

        Raw state, other participants, unselected questions and incomplete work
        never enter the projection. Recorded text is copied, never re-rendered.
        """
        history = []
        for selection in selections:
            rows = self.rows(
                "SELECT i.id, r.survey, s.answers, b.stems FROM workflow_items i "
                "JOIN workflow_item_renders r ON r.work_item_id = i.id "
                "JOIN workflow_submissions s ON s.work_item_id = i.id "
                "LEFT JOIN workflow_item_stems b ON b.work_item_id = i.id "
                "WHERE i.instance_id = ? AND i.participant_id = ? "
                "AND i.step_name = ? AND i.status = 'completed'",
                (instance_id, participant_id, selection.source_step),
            )
            if not rows:
                continue
            row = rows[0]
            questions = {
                q["question_name"]: q
                for q in json.loads(row["survey"])["questions"]
                if "question_name" in q
            }
            answers = json.loads(row["answers"])
            stems = json.loads(row["stems"]) if row["stems"] is not None else {}
            observation = self.submission_observation(row["id"])
            prefix = ""
            if observation is not None:
                display = observation["display"]
                prefix = display["title"] + "\n" + display["text"] + "\n\n"
                if self.deadline_action(row["id"]) == "answer":
                    prefix = (
                        "Automatic timeout context (server observation):\n" + prefix
                    )
            for name in selection.questions:
                if name not in answers:
                    continue  # A routed/skipped question was not answered.
                question = questions[name]
                history.append(
                    {
                        "source_step": selection.source_step,
                        "source_item_id": row["id"],
                        "question_name": name,
                        "question_text": prefix
                        + stems.get(name, question["question_text"]),
                        "answer": answers[name],
                        **(
                            {"response_source": "timeout"}
                            if self.deadline_action(row["id"]) == "answer"
                            else {}
                        ),
                        **(
                            {"question_options": question["question_options"]}
                            if "question_options" in question
                            else {}
                        ),
                    }
                )
        return history

    def pending_outbox(self, instance_id: str | None = None) -> list[sqlite3.Row]:
        return self.rows(
            "SELECT outbox.* FROM workflow_outbox AS outbox JOIN workflow_items AS items "
            "ON items.id = outbox.work_item_id JOIN workflow_instances AS instances "
            "ON instances.id = items.instance_id WHERE outbox.status = 'pending' "
            "AND instances.status = 'running' "
            "AND items.status IN ('ready', 'in_progress') "
            "AND NOT EXISTS (SELECT 1 FROM workflow_outbox_claims AS claims "
            "WHERE claims.outbox_id = outbox.id) "
            + ("AND items.instance_id = ? " if instance_id is not None else "")
            + "ORDER BY outbox.created_at, outbox.id",
            (instance_id,) if instance_id is not None else (),
        )

    def instance_status(self, instance_id: str) -> str:
        return self.rows(
            "SELECT status FROM workflow_instances WHERE id = ?", (instance_id,)
        )[0]["status"]

    def pause_checks(self, instance_id: str) -> set[str]:
        return {
            r["rule_name"]
            for r in self.rows(
                "SELECT rule_name FROM workflow_pause_checks WHERE instance_id = ?",
                (instance_id,),
            )
        }

    def record_pause_check(self, instance_id, rule_name, matched, evidence):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            status = db.execute(
                "SELECT status FROM workflow_instances WHERE id = ?", (instance_id,)
            ).fetchone()["status"]
            if status != "running":
                db.rollback()
                return False
            changed = db.execute(
                "INSERT OR IGNORE INTO workflow_pause_checks VALUES (?, ?, ?, ?)",
                (instance_id, rule_name, int(matched), canonical_data(evidence)),
            ).rowcount
            if changed and matched:
                db.execute(
                    "UPDATE workflow_instances SET status = 'paused' WHERE id = ?",
                    (instance_id,),
                )
                self._event(
                    db, instance_id, "workflow.paused", {"rule": rule_name, **evidence}
                )
            db.commit()
            return bool(changed and matched)

    def resume_paused(self, instance_id: str) -> None:
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            changed = db.execute(
                "UPDATE workflow_instances SET status = 'running' WHERE id = ? AND status = 'paused'",
                (instance_id,),
            ).rowcount
            if not changed:
                db.rollback()
                raise ValueError("workflow is not paused")
            self._event(db, instance_id, "workflow.resumed", {})
            db.commit()

    def claim_outbox(self, outbox_id: str) -> str | None:
        """Exclusively claim pending delivery before calling an external adapter.

        Claims survive errors and restarts. Reconcile any external side effect
        before explicitly releasing an abandoned claim; automatic expiry could
        let a second dispatcher duplicate a slow or interrupted delivery.
        """
        token = str(uuid4())
        with self.connect() as db:
            changed = db.execute(
                "INSERT OR IGNORE INTO workflow_outbox_claims "
                "SELECT outbox.id, ?, ? FROM workflow_outbox AS outbox "
                "JOIN workflow_items AS items ON items.id = outbox.work_item_id "
                "JOIN workflow_instances AS instances ON instances.id = items.instance_id "
                "WHERE outbox.id = ? AND outbox.status = 'pending' "
                "AND instances.status = 'running' "
                "AND items.status IN ('ready', 'in_progress')",
                (token, self.now(), outbox_id),
            ).rowcount
        return token if changed else None

    def release_outbox_claim(self, outbox_id: str, *, claim_token: str) -> None:
        """Allow retry after the owner has stopped and delivery was reconciled."""
        with self.connect() as db:
            changed = db.execute(
                "DELETE FROM workflow_outbox_claims WHERE outbox_id = ? AND token = ?",
                (outbox_id, claim_token),
            ).rowcount
            if not changed:
                raise ValueError("outbox claim is no longer owned by this dispatcher")

    def mark_delivered(self, outbox_id: str, *, claim_token: str | None = None) -> None:
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            claim = db.execute(
                "SELECT token FROM workflow_outbox_claims WHERE outbox_id = ?",
                (outbox_id,),
            ).fetchone()
            if (claim["token"] if claim else None) != claim_token:
                raise ValueError("outbox claim is no longer owned by this dispatcher")
            changed = db.execute(
                "UPDATE workflow_outbox SET status = 'delivered' WHERE id = ? AND status = 'pending'",
                (outbox_id,),
            ).rowcount
            if not changed:
                raise ValueError("outbox delivery is no longer pending")
            db.execute(
                "DELETE FROM workflow_outbox_claims WHERE outbox_id = ?", (outbox_id,)
            )

    def record_external_task(
        self,
        *,
        provider: str,
        work_item_id: str,
        resource_id: str,
        delivery_id: str | None = None,
    ) -> None:
        with self.connect() as db:
            db.execute(
                """
                INSERT INTO workflow_external_tasks
                    (provider, work_item_id, resource_id, delivery_id, status, created_at, completed_at)
                VALUES (?, ?, ?, ?, 'waiting', ?, NULL)
                ON CONFLICT(provider, work_item_id) DO NOTHING
                """,
                (provider, work_item_id, resource_id, delivery_id, self.now()),
            )

    def external_tasks(
        self, provider: str, *, status: str = "waiting"
    ) -> list[sqlite3.Row]:
        return self.rows(
            "SELECT * FROM workflow_external_tasks WHERE provider = ? AND status = ? ORDER BY created_at",
            (provider, status),
        )

    def complete_external_task(
        self, provider: str, work_item_id: str, *, status: str = "completed"
    ) -> None:
        if status not in {"completed", "cancelled"}:
            raise ValueError(f"unsupported external task status {status!r}")
        with self.connect() as db:
            db.execute(
                "UPDATE workflow_external_tasks SET status = ?, completed_at = ? WHERE provider = ? AND work_item_id = ?",
                (status, self.now(), provider, work_item_id),
            )

    def mark_opened(self, item_id: str) -> None:
        with self.connect() as db:
            db.execute(
                "UPDATE workflow_items SET status = 'in_progress', opened_at = COALESCE(opened_at, ?) WHERE id = ? AND status IN ('ready', 'in_progress')",
                (self.now(), item_id),
            )

    def start_attempt(self, item_id: str, *, lease_seconds: float) -> dict[str, Any]:
        if lease_seconds <= 0:
            raise ValueError("lease duration must be positive")
        now = datetime.fromisoformat(self.now())
        expires = now + timedelta(seconds=lease_seconds)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            item = db.execute(
                "SELECT * FROM workflow_items WHERE id = ?", (item_id,)
            ).fetchone()
            if item is None or item["status"] not in ("ready", "in_progress"):
                db.rollback()
                raise ValueError(f"work item {item_id!r} cannot start an attempt")
            active = db.execute(
                """
                SELECT * FROM workflow_attempts
                WHERE work_item_id = ? AND status = 'running'
                  AND lease_expires_at > ?
                """,
                (item_id, now.isoformat()),
            ).fetchone()
            if active is not None:
                db.rollback()
                raise ValueError(f"work item {item_id!r} already has an active lease")
            number = (
                db.execute(
                    "SELECT COUNT(*) AS n FROM workflow_attempts WHERE work_item_id = ?",
                    (item_id,),
                ).fetchone()["n"]
                + 1
            )
            attempt_id = str(uuid4())
            db.execute(
                """
                INSERT INTO workflow_attempts VALUES
                    (?, ?, ?, 'running', ?, NULL, NULL, ?, NULL)
                """,
                (attempt_id, item_id, number, expires.isoformat(), now.isoformat()),
            )
            db.execute(
                "UPDATE workflow_items SET status = 'in_progress', opened_at = COALESCE(opened_at, ?) WHERE id = ?",
                (now.isoformat(), item_id),
            )
            self._event(
                db,
                item["instance_id"],
                "work_item.attempt_started",
                {
                    "work_item_id": item_id,
                    "attempt_id": attempt_id,
                    "attempt_number": number,
                    "lease_expires_at": expires.isoformat(),
                },
            )
            db.commit()
        return {"id": attempt_id, "number": number, "lease_expires_at": expires}

    def finish_attempt(
        self,
        attempt_id: str,
        *,
        status: str,
        error_kind: str | None = None,
        error_message: str | None = None,
    ) -> None:
        if status not in ("succeeded", "failed", "abandoned"):
            raise ValueError(f"unsupported attempt status {status!r}")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            attempt = db.execute(
                "SELECT * FROM workflow_attempts WHERE id = ?", (attempt_id,)
            ).fetchone()
            if attempt is None or attempt["status"] != "running":
                db.rollback()
                return
            item = db.execute(
                "SELECT * FROM workflow_items WHERE id = ?",
                (attempt["work_item_id"],),
            ).fetchone()
            db.execute(
                """
                UPDATE workflow_attempts SET status = ?, error_kind = ?,
                    error_message = ?, finished_at = ? WHERE id = ?
                """,
                (status, error_kind, error_message, self.now(), attempt_id),
            )
            self._event(
                db,
                item["instance_id"],
                "work_item.attempt_finished",
                {
                    "work_item_id": item["id"],
                    "attempt_id": attempt_id,
                    "attempt_number": attempt["attempt_number"],
                    "status": status,
                    "error_kind": error_kind,
                },
            )
            db.commit()

    def attempts(self, item_id: str) -> list[sqlite3.Row]:
        return self.rows(
            "SELECT * FROM workflow_attempts WHERE work_item_id = ? ORDER BY attempt_number",
            (item_id,),
        )

    def retry_item(self, item_id: str, *, reason: str) -> bool:
        changed = self.make_ready(item_id)
        if changed:
            item = self.item(item_id)
            with self.connect() as db:
                self._event(
                    db,
                    item["instance_id"],
                    "work_item.retry_scheduled",
                    {"work_item_id": item_id, "reason": reason},
                )
        return changed

    def retry_failed_items(self, instance_id, item_ids, *, max_attempts=3):
        """Explicit operator recovery; never replace accepted answers or effects."""
        item_ids = tuple(dict.fromkeys(item_ids))
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            for item_id in item_ids:
                item = db.execute(
                    "SELECT * FROM workflow_items WHERE id = ?", (item_id,)
                ).fetchone()
                if (
                    item is None
                    or item["instance_id"] != instance_id
                    or item["status"] != "failed"
                ):
                    raise ValueError(
                        "Only failed items from this instance can be retried"
                    )
                if db.execute(
                    "SELECT 1 FROM workflow_submission_intents WHERE work_item_id = ?",
                    (item_id,),
                ).fetchone():
                    raise ValueError(
                        "Recover accepted submission effects instead of retrying"
                    )
                count = db.execute(
                    "SELECT COUNT(*) FROM workflow_attempts WHERE work_item_id = ?",
                    (item_id,),
                ).fetchone()[0]
                if count >= max_attempts:
                    raise ValueError("Retry attempts exhausted")
            for item_id in item_ids:
                db.execute(
                    "UPDATE workflow_items SET status = 'ready', completed_at = NULL WHERE id = ?",
                    (item_id,),
                )
                self._event(
                    db,
                    instance_id,
                    "work_item.retry_scheduled",
                    {
                        "work_item_id": item_id,
                        "reason": "operator requested failed executor retry",
                    },
                )
            if (
                item_ids
                and not db.execute(
                    "SELECT 1 FROM workflow_items WHERE instance_id = ? AND status = 'failed'",
                    (instance_id,),
                ).fetchone()
            ):
                db.execute(
                    "UPDATE workflow_instances SET status = 'running', completed_at = NULL WHERE id = ? AND status = 'failed'",
                    (instance_id,),
                )
            db.commit()
        return list(item_ids)

    def fail_item(self, item_id: str, *, reason: str) -> bool:
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            item = db.execute(
                "SELECT * FROM workflow_items WHERE id = ?", (item_id,)
            ).fetchone()
            if item is None or item["status"] not in ("ready", "in_progress"):
                db.rollback()
                return False
            db.execute(
                "UPDATE workflow_items SET status = 'failed', completed_at = ? WHERE id = ?",
                (self.now(), item_id),
            )
            db.execute(
                "UPDATE workflow_instances SET status = 'failed', completed_at = ? WHERE id = ?",
                (self.now(), item["instance_id"]),
            )
            self._event(
                db,
                item["instance_id"],
                "work_item.failed",
                {"work_item_id": item_id, "reason": reason},
            )
            db.commit()
            return True

    def recover_items(self, instance_id: str, *, max_attempts: int) -> list[str]:
        """Requeue abandoned deliveries and attempts whose leases have expired."""
        recovered: list[str] = []
        now = self.now()
        for item in self.items(instance_id):
            if item["status"] not in ("ready", "in_progress"):
                continue
            if item["status"] == "ready":
                pending = self.rows(
                    "SELECT id FROM workflow_outbox WHERE work_item_id = ? AND status = 'pending'",
                    (item["id"],),
                )
                if pending:
                    continue
            attempts = self.attempts(item["id"])
            active = next(
                (
                    attempt
                    for attempt in attempts
                    if attempt["status"] == "running"
                    and attempt["lease_expires_at"] > now
                ),
                None,
            )
            if active is not None:
                continue
            for attempt in attempts:
                if attempt["status"] == "running":
                    self.finish_attempt(
                        attempt["id"],
                        status="abandoned",
                        error_kind="lease_expired",
                        error_message="attempt lease expired before completion",
                    )
            if len(attempts) >= max_attempts:
                if (
                    attempts[-1]["error_kind"] == "invalid_answer"
                    and self.deadline(item["id"]) is not None
                    and self.submission_intent(item["id"]) is None
                ):
                    # Bounded live-model retries are exhausted, but the
                    # declared expiry policy still owns this pending item.
                    # Recovery must not stop that clock or the other actors.
                    continue
                self.fail_item(item["id"], reason="retry attempts exhausted")
                continue
            self.retry_item(item["id"], reason="resuming abandoned work item")
            recovered.append(item["id"])
        return recovered

    def record_render(
        self,
        item_id: str,
        *,
        survey: Mapping[str, Any],
        shared_state: Mapping[str, Any],
        state_versions: Mapping[str, int],
        participant_history: Iterable[Mapping[str, Any]] = (),
        question_stems: Mapping[str, str] | None = None,
    ) -> dict[str, Any]:
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            inserted = db.execute(
                """
                INSERT INTO workflow_item_renders
                    (work_item_id, survey, shared_state, state_versions, rendered_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(work_item_id) DO NOTHING
                """,
                (
                    item_id,
                    json.dumps(dict(survey)),
                    json.dumps(dict(shared_state)),
                    json.dumps(dict(state_versions)),
                    self.now(),
                ),
            )
            if inserted.rowcount:
                db.execute(
                    "INSERT INTO workflow_item_stems (work_item_id, stems) VALUES (?, ?)",
                    (item_id, json.dumps(dict(question_stems or {}), allow_nan=False)),
                )
                db.execute(
                    "INSERT INTO workflow_item_history (work_item_id, history) VALUES (?, ?)",
                    (item_id, json.dumps(list(participant_history), allow_nan=False)),
                )
        return self.rendered_item(item_id)

    def rendered_item(self, item_id: str) -> dict[str, Any] | None:
        rows = self.rows(
            "SELECT * FROM workflow_item_renders WHERE work_item_id = ?", (item_id,)
        )
        if not rows:
            return None
        row = rows[0]
        history = self.rows(
            "SELECT history FROM workflow_item_history WHERE work_item_id = ?",
            (item_id,),
        )
        return {
            "survey": json.loads(row["survey"]),
            "shared_state": json.loads(row["shared_state"]),
            "state_versions": json.loads(row["state_versions"]),
            "rendered_at": row["rendered_at"],
            "participant_history": json.loads(history[0]["history"]) if history else [],
        }

    def question_stems(self, item_id: str) -> dict[str, str]:
        """Frozen current-question text before participant recall was appended."""
        rows = self.rows(
            "SELECT stems FROM workflow_item_stems WHERE work_item_id = ?", (item_id,)
        )
        return json.loads(rows[0]["stems"]) if rows else {}

    def item_answers(self, item_id: str) -> dict[str, Any] | None:
        rows = self.rows(
            "SELECT answers FROM workflow_submissions WHERE work_item_id = ?",
            (item_id,),
        )
        return json.loads(rows[0]["answers"]) if rows else None

    def record_observation(self, item_id, *, display, shared_state, state_versions):
        # Identity depends only on the offered text, not hidden state changes.
        # Reusing an identical display preserves its original supporting snapshot.
        identifier = definition_fingerprint({"item": item_id, "display": display})
        with self.connect() as db:
            db.execute(
                "INSERT OR IGNORE INTO workflow_live_observations VALUES (?, ?, ?, ?, ?, ?)",
                (
                    identifier,
                    item_id,
                    canonical_data(display),
                    canonical_data(shared_state),
                    canonical_data(state_versions),
                    self.now(),
                ),
            )
        return self.observation(item_id, identifier)

    def observation(self, item_id, identifier):
        rows = self.rows(
            "SELECT * FROM workflow_live_observations WHERE id = ? AND work_item_id = ?",
            (identifier, item_id),
        )
        if not rows:
            raise ValueError("Unknown observation for this work item")
        row = dict(rows[0])
        return {
            **row,
            "display": json.loads(row["display"]),
            "shared_state": json.loads(row["shared_state"]),
            "state_versions": json.loads(row["state_versions"]),
        }

    def submission_observation(self, item_id):
        rows = self.rows(
            "SELECT observation_id FROM workflow_submission_observations WHERE work_item_id = ?",
            (item_id,),
        )
        return self.observation(item_id, rows[0]["observation_id"]) if rows else None

    def complete(
        self, item_id: str, answers: Mapping[str, Any], idempotency_key: str
    ) -> bool:
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            duplicate = db.execute(
                "SELECT work_item_id, answers FROM workflow_submissions WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
            if duplicate is not None:
                if duplicate["work_item_id"] != item_id or canonical_data(
                    json.loads(duplicate["answers"])
                ) != canonical_data(dict(answers)):
                    raise ValueError(
                        "submission idempotency key was reused with different content"
                    )
                db.rollback()
                return True
            item = db.execute(
                "SELECT * FROM workflow_items WHERE id = ?", (item_id,)
            ).fetchone()
            if item is None or item["status"] not in (
                "ready",
                "in_progress",
                "committing",
            ):
                db.rollback()
                raise ValueError(
                    f"work item {item_id!r} cannot be submitted from its current state"
                )
            intent = db.execute(
                "SELECT * FROM workflow_submission_intents WHERE work_item_id = ?",
                (item_id,),
            ).fetchone()
            if intent is not None:
                if intent["idempotency_key"] != idempotency_key or intent[
                    "answers"
                ] != canonical_data(dict(answers)):
                    raise ValueError("accepted submission is immutable")
                pending = db.execute(
                    "SELECT 1 FROM workflow_effects WHERE work_item_id = ? AND applied = 0",
                    (item_id,),
                ).fetchone()
                if pending:
                    raise ValueError(
                        "submission still has pending shared-state effects"
                    )
            db.execute(
                "INSERT INTO workflow_submissions VALUES (?, ?, ?, ?, ?)",
                (
                    str(uuid4()),
                    item_id,
                    idempotency_key,
                    json.dumps(dict(answers)),
                    self.now(),
                ),
            )
            db.execute(
                "UPDATE workflow_items SET status = 'completed', completed_at = ? WHERE id = ?",
                (self.now(), item_id),
            )
            self._event(
                db,
                item["instance_id"],
                "work_item.completed",
                {
                    "work_item_id": item_id,
                    "step_name": item["step_name"],
                    "participant_id": item["participant_id"],
                },
            )
            if intent is not None and intent["attempt_id"] is not None:
                attempt = db.execute(
                    "SELECT * FROM workflow_attempts WHERE id = ?",
                    (intent["attempt_id"],),
                ).fetchone()
                if attempt is not None and attempt["status"] == "running":
                    db.execute(
                        "UPDATE workflow_attempts SET status = 'succeeded', finished_at = ? WHERE id = ?",
                        (self.now(), attempt["id"]),
                    )
                    self._event(
                        db,
                        item["instance_id"],
                        "work_item.attempt_finished",
                        {
                            "work_item_id": item_id,
                            "attempt_id": attempt["id"],
                            "attempt_number": attempt["attempt_number"],
                            "status": "succeeded",
                            "error_kind": None,
                        },
                    )
            db.commit()
            return True

    def prepare_submission(
        self,
        item_id: str,
        answers: Mapping[str, Any],
        idempotency_key: str,
        *,
        attempt_id: str | None,
        operations: Iterable[Mapping[str, Any]],
        observation_id: str | None = None,
        deadline_expired: bool = False,
    ) -> bool:
        """Accept one immutable response and its effects before any external write.

        Returns false for an already completed identical submission. A response
        accepted here owns its effects even if the answering worker later exits.
        """
        encoded = canonical_data(dict(answers))
        effects = [canonical_data(dict(operation)) for operation in operations]
        if not idempotency_key:
            raise ValueError("submission idempotency key must be non-empty")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            item = db.execute(
                "SELECT * FROM workflow_items WHERE id = ?", (item_id,)
            ).fetchone()
            if item is None:
                raise KeyError(f"unknown work item {item_id!r}")
            if (
                observation_id is not None
                and db.execute(
                    "SELECT 1 FROM workflow_live_observations WHERE id = ? AND work_item_id = ?",
                    (observation_id, item_id),
                ).fetchone()
                is None
            ):
                raise ValueError("Unknown observation for this work item")
            accepted = db.execute(
                "SELECT idempotency_key, answers FROM workflow_submission_intents WHERE work_item_id = ?",
                (item_id,),
            ).fetchone()
            if accepted is not None:
                observed = db.execute(
                    "SELECT observation_id FROM workflow_submission_observations WHERE work_item_id = ?",
                    (item_id,),
                ).fetchone()
                if (
                    accepted["idempotency_key"] != idempotency_key
                    or canonical_data(json.loads(accepted["answers"])) != encoded
                    or (observed["observation_id"] if observed else None)
                    != observation_id
                ):
                    raise ValueError(
                        "work item already has different content; its accepted submission is immutable"
                    )
                db.commit()
                return item["status"] != "completed"
            for table in ("workflow_submissions", "workflow_submission_intents"):
                duplicate = db.execute(
                    f"SELECT work_item_id, answers FROM {table} WHERE idempotency_key = ?",
                    (idempotency_key,),
                ).fetchone()
                if duplicate is not None:
                    if (
                        duplicate["work_item_id"] != item_id
                        or canonical_data(json.loads(duplicate["answers"])) != encoded
                    ):
                        raise ValueError(
                            "submission idempotency key was reused with different content"
                        )
                    db.commit()
                    return item["status"] != "completed"
            if item["status"] not in ("ready", "in_progress"):
                raise ValueError(
                    f"work item {item_id!r} cannot accept a submission from {item['status']!r}"
                )
            instance = db.execute(
                "SELECT status FROM workflow_instances WHERE id = ?",
                (item["instance_id"],),
            ).fetchone()
            if instance["status"] != "running":
                raise ValueError("workflow instance is not running")
            deadline = db.execute(
                "SELECT due_at, config FROM workflow_deadlines WHERE work_item_id = ?",
                (item_id,),
            ).fetchone()
            expired = deadline is not None and deadline["due_at"] <= self.now()
            if deadline_expired:
                if (
                    not expired
                    or json.loads(deadline["config"])["on_expiry"] != "answer"
                    or attempt_id is not None
                ):
                    raise ValueError("No answer deadline is due for this work item")
                self._record_deadline_action(db, item, "answer")
            elif expired:
                raise ValueError("This work item's deadline has expired")
            if attempt_id is not None:
                attempt = db.execute(
                    "SELECT * FROM workflow_attempts WHERE id = ?", (attempt_id,)
                ).fetchone()
                if (
                    attempt is None
                    or attempt["work_item_id"] != item_id
                    or attempt["status"] != "running"
                    or attempt["lease_expires_at"] <= self.now()
                ):
                    raise ValueError("submission attempt does not own a current lease")
            elif db.execute(
                "SELECT 1 FROM workflow_attempts WHERE work_item_id = ? AND status = 'running'",
                (item_id,),
            ).fetchone():
                raise ValueError(
                    "submission must identify the attempt holding the lease"
                )
            db.execute(
                "INSERT INTO workflow_submission_intents VALUES (?, ?, ?, ?, ?)",
                (item_id, idempotency_key, encoded, attempt_id, self.now()),
            )
            if observation_id is not None:
                db.execute(
                    "INSERT INTO workflow_submission_observations VALUES (?, ?)",
                    (item_id, observation_id),
                )
            for position, operation in enumerate(effects):
                db.execute(
                    "INSERT INTO workflow_effects VALUES (?, ?, ?, 0)",
                    (item_id, position, operation),
                )
            db.execute(
                "UPDATE workflow_items SET status = 'committing' WHERE id = ?",
                (item_id,),
            )
            self._event(
                db,
                item["instance_id"],
                "work_item.submission_accepted",
                {"work_item_id": item_id, "attempt_id": attempt_id},
            )
            db.commit()
            return True

    def submission_intent(self, item_id: str) -> dict[str, Any] | None:
        rows = self.rows(
            "SELECT * FROM workflow_submission_intents WHERE work_item_id = ?",
            (item_id,),
        )
        if not rows:
            return None
        return {**dict(rows[0]), "answers": json.loads(rows[0]["answers"])}

    def pending_effects(self, item_id: str) -> list[dict[str, Any]]:
        return [
            {"position": row["position"], "operation": json.loads(row["operation"])}
            for row in self.rows(
                "SELECT * FROM workflow_effects WHERE work_item_id = ? AND applied = 0 ORDER BY position",
                (item_id,),
            )
        ]

    def effect_applied(self, item_id: str, position: int) -> None:
        with self.connect() as db:
            db.execute(
                "UPDATE workflow_effects SET applied = 1 WHERE work_item_id = ? AND position = ?",
                (item_id, position),
            )

    def finish_instance_if_complete(self, instance_id: str) -> bool:
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            remaining = db.execute(
                "SELECT COUNT(*) AS n FROM workflow_items WHERE instance_id = ? AND status NOT IN ('completed', 'skipped', 'superseded')",
                (instance_id,),
            ).fetchone()["n"]
            if remaining:
                db.rollback()
                return False
            changed = db.execute(
                "UPDATE workflow_instances SET status = 'completed', completed_at = ? WHERE id = ? AND status = 'running'",
                (self.now(), instance_id),
            ).rowcount
            if changed:
                self._event(db, instance_id, "workflow.completed", {})
            db.commit()
            return bool(changed)

    def events(self, instance_id: str) -> list[dict[str, Any]]:
        return [
            {
                "sequence": row["sequence"],
                "kind": row["kind"],
                **json.loads(row["payload"]),
            }
            for row in self.rows(
                "SELECT * FROM workflow_events WHERE instance_id = ? ORDER BY sequence",
                (instance_id,),
            )
        ]

    def _event(
        self,
        db: sqlite3.Connection,
        instance_id: str,
        kind: str,
        payload: Mapping[str, Any],
    ) -> None:
        db.execute(
            "INSERT INTO workflow_events(instance_id, kind, payload, created_at) VALUES (?, ?, ?, ?)",
            (instance_id, kind, json.dumps(dict(payload)), self.now()),
        )
