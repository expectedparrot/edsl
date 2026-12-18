"""Opt-in local operator traces; never included in participant snapshots."""

from datetime import datetime, timezone
import hashlib
import json
import os
import re
import secrets
import sqlite3
import time
from uuid import uuid4


def now():
    return datetime.now(timezone.utc).isoformat()


def clean(value):
    """Redact credentials, retaining participant prompts and provider content."""
    if isinstance(value, dict):
        return {
            str(k): (
                "[redacted]"
                if re.fullmatch(
                    r"(?i)(api[_-]?key|authorization|access[_-]?token|secret|password|api[_-]?token)",
                    str(k),
                )
                else clean(v)
            )
            for k, v in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [clean(v) for v in value]
    if isinstance(value, str):
        for name, secret in os.environ.items():
            if len(secret) >= 8 and re.search(
                r"(API_KEY|ACCESS_TOKEN|SECRET|PASSWORD)$", name
            ):
                value = value.replace(secret, "[redacted]")
        return re.sub(r"(?i)Bearer\s+[A-Za-z0-9._~-]+", "Bearer [redacted]", value)
    if value is None or type(value) in (bool, int, float):
        return value
    return f"<{type(value).__name__} omitted>"


class LiveDebug:
    def __init__(self, runtime):
        self.runtime = runtime
        access = runtime.root / "debug-access.json"
        if access.exists():
            self.token = json.loads(access.read_text())["token"]
        else:
            self.token = secrets.token_urlsafe(32)
            with access.open("x") as f:
                access.chmod(0o600)
                json.dump({"version": 1, "token": self.token}, f)
        self.cookie_name = runtime.cookie_name + "_debug"
        self.path = runtime.root / "debug.sqlite"
        with self.connect() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS calls (id TEXT PRIMARY KEY, attempt_id TEXT NOT NULL, started_at TEXT NOT NULL, summary TEXT NOT NULL, detail TEXT NOT NULL)"
            )
            db.execute("CREATE INDEX IF NOT EXISTS calls_attempt ON calls(attempt_id)")
            db.execute("CREATE INDEX IF NOT EXISTS calls_started ON calls(started_at)")
            db.execute(
                "UPDATE calls SET summary=json_set(summary,'$.status','interrupted'), detail=json_set(detail,'$.status','interrupted') WHERE json_extract(summary,'$.status')='running'"
            )
        self.path.chmod(0o600)
        self.import_results()

    def connect(self):
        return sqlite3.connect(self.path, timeout=10)

    def authorized(self, token):
        return isinstance(token, str) and secrets.compare_digest(token, self.token)

    def save(self, record):
        record = clean(record)
        summary = {
            k: v
            for k, v in record.items()
            if k
            not in {
                "request",
                "response",
                "decoded_answers",
                "error",
                "model_parameters",
            }
        }
        with self.connect() as db:
            db.execute(
                "INSERT OR REPLACE INTO calls VALUES (?, ?, ?, ?, ?)",
                (
                    record["id"],
                    record["attempt_id"],
                    record["started_at"],
                    json.dumps(summary),
                    json.dumps(record),
                ),
            )

    def _execution(self, record):
        attempts = self.runtime.store.attempts(record["work_item_id"])
        attempt = next(
            (dict(a) for a in attempts if a["id"] == record["attempt_id"]), None
        )
        if attempt:
            record["execution_status"] = attempt["status"]
            record["execution_error"] = clean(attempt["error_kind"])
        return record

    def listing(self, offset=0, limit=50):
        with self.connect() as db:
            total = db.execute("SELECT COUNT(*) FROM calls").fetchone()[0]
            rows = db.execute(
                "SELECT summary FROM calls ORDER BY started_at DESC, id DESC LIMIT ? OFFSET ?",
                (limit, offset),
            ).fetchall()
        return {
            "calls": [self._execution(json.loads(row[0])) for row in rows],
            "total": total,
            "offset": offset,
            "limit": limit,
        }

    def detail(self, call_id):
        with self.connect() as db:
            row = db.execute(
                "SELECT detail FROM calls WHERE id=?", (call_id,)
            ).fetchone()
        if row is None:
            raise KeyError(call_id)
        return self._execution(json.loads(row[0]))

    def capture(self, item, attempt, survey):
        from edsl.language_models.call_observer import observe_model_calls

        async def traced(model, original, params, question_name):
            record = {
                "id": str(uuid4()),
                "attempt_id": attempt["id"],
                "attempt_number": attempt["number"],
                "work_item_id": item["id"],
                "step": item["step_name"],
                "participant": item["participant_id"],
                "question": question_name
                or params.get("question_name")
                or (
                    survey.question_names[0]
                    if len(survey.question_names) == 1
                    else "Multiple-question interview"
                ),
                "model": model.model,
                "service": model._inference_service_,
                "model_parameters": model.to_dict().get("parameters", {}),
                "started_at": now(),
                "finished_at": None,
                "duration_ms": None,
                "status": "running",
                "source": "captured",
                "request": {
                    key: params[key]
                    for key in (
                        "system_prompt",
                        "user_prompt",
                        "response_schema",
                        "response_schema_name",
                        "cache_key",
                    )
                    if key in params
                },
            }
            if params.get("files_list"):
                record["request"]["attachments"] = {
                    "count": len(params["files_list"]),
                    "note": "Attachment bodies are not included in this text trace.",
                }
            self.save(record)
            started = time.monotonic()
            try:
                response = await original(**params)
            except BaseException as exc:
                record.update(
                    status="error",
                    error={"type": type(exc).__name__, "message": str(exc)},
                )
                raise
            else:
                record.update(status="response", response=response)
                return response
            finally:
                record.update(
                    finished_at=now(),
                    duration_ms=round((time.monotonic() - started) * 1000, 1),
                )
                self.save(record)

        return observe_model_calls(traced)

    def annotate(self, attempt_id, results):
        with self.connect() as db:
            records = [
                json.loads(row[0])
                for row in db.execute(
                    "SELECT detail FROM calls WHERE attempt_id=?", (attempt_id,)
                )
            ]
        for row in results.to_dict().get("data", []):
            for question, key in row.get("cache_keys", {}).items():
                raw = clean(
                    row.get("raw_model_response", {}).get(
                        question + "_raw_model_response"
                    )
                )
                matches = [
                    record
                    for record in records
                    if record["status"] == "response"
                    and record.get("request", {}).get("cache_key") == key
                    and record.get("response") == raw
                ]
                if not matches:
                    continue
                record = max(matches, key=lambda r: r["started_at"])
                record["question"] = question
                record["decoded_answers"] = {
                    question: row.get("answer", {}).get(question)
                }
                self.save(record)

    def import_results(self):
        """Backfill only saved evidence; never invent missing calls or retries."""
        for item in self.runtime.store.items(self.runtime.instance_id):
            agent = self.runtime.agents[item["participant_id"]]
            if (
                self.runtime.experiment.execution_plan.resolve(agent.traits).kind
                != "llm"
            ):
                continue
            for attempt in self.runtime.store.attempts(item["id"]):
                with self.connect() as db:
                    if db.execute(
                        "SELECT 1 FROM calls WHERE attempt_id=?", (attempt["id"],)
                    ).fetchone():
                        continue
                path = (
                    self.runtime.root / "results" / f"{item['id']}-{attempt['id']}.json"
                )
                if not path.exists():
                    record = {
                        "id": hashlib.sha256(attempt["id"].encode()).hexdigest(),
                        "attempt_id": attempt["id"],
                        "attempt_number": attempt["attempt_number"],
                        "work_item_id": item["id"],
                        "step": item["step_name"],
                        "participant": item["participant_id"],
                        "question": "Attempt without saved call evidence",
                        "model": self.runtime.experiment.execution_plan.resolve(
                            agent.traits
                        ).options.get("model"),
                        "service": None,
                        "started_at": attempt["started_at"],
                        "finished_at": attempt["finished_at"],
                        "duration_ms": None,
                        "status": "unavailable",
                        "source": "attempt",
                        "error": {
                            "type": attempt["error_kind"],
                            "message": attempt["error_message"],
                        },
                        "request": None,
                        "response": None,
                    }
                    self.save(record)
                    continue
                for row in json.loads(path.read_text()).get("data", []):
                    prompts = row.get("prompt", {})
                    for q in row.get("answer", {}):

                        def prompt(kind):
                            v = prompts.get(q + "_" + kind + "_prompt")
                            return v.get("text") if isinstance(v, dict) else v

                        record = {
                            "id": hashlib.sha256(
                                (attempt["id"] + ":" + q).encode()
                            ).hexdigest(),
                            "attempt_id": attempt["id"],
                            "attempt_number": attempt["attempt_number"],
                            "work_item_id": item["id"],
                            "step": item["step_name"],
                            "participant": item["participant_id"],
                            "question": q,
                            "model": row.get("model", {}).get("model"),
                            "service": row.get("model", {}).get("inference_service"),
                            "model_parameters": row.get("model", {}).get("parameters"),
                            "started_at": attempt["started_at"],
                            "finished_at": attempt["finished_at"],
                            "duration_ms": None,
                            "status": "response",
                            "source": "saved_results",
                            "request": {
                                "system_prompt": prompt("system"),
                                "user_prompt": prompt("user"),
                            },
                            "response": row.get("raw_model_response", {}).get(
                                q + "_raw_model_response"
                            ),
                            "decoded_answers": {q: row["answer"][q]},
                        }
                        self.save(record)
