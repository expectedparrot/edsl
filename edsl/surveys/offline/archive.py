"""Portable session archive validation and conversion to EDSL human responses."""

import json
import operator
from datetime import datetime
from typing import Annotated, Literal, Union

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    TypeAdapter,
    ValidationError,
    field_validator,
    JsonValue,
)

from .answer_schema import valid_recorded_answer
from .snapshot import digest


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


Scalar = Union[str, int, float]
Answer = JsonValue
Timestamp = Annotated[str, Field(pattern=r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$")]
Worker = Annotated[str, Field(min_length=1, pattern=r"\S")]
Version = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
SessionID = Annotated[
    str,
    Field(
        pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
    ),
]


class Session(Record):
    session_id: SessionID
    survey_id: str
    survey_version: Version
    fieldworker_id: Worker
    started_at: Timestamp
    completed_at: Union[Timestamp, None]
    status: Literal["in_progress", "completed", "abandoned"]
    question_order: list[str]
    option_order: dict[str, list[Scalar]]
    answers: dict[str, Answer]
    current_question: Union[str, None]
    draft: Union[Answer, None]


class Archive(Record):
    format: Literal["edsl.offline-archive"]
    schema_version: Literal[1]
    exported_at: Timestamp
    survey_id: str
    survey_version: Version
    fieldworker_id: str
    sessions: list[Session]
    session_count: Annotated[int, Field(ge=0)]

    @field_validator("schema_version", mode="before")
    @classmethod
    def integer_version(cls, value):
        if type(value) is not int:
            raise ValueError("Expected an integer archive version.")
        return value


def _time(value):
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%S.%fZ")


def _identity(record, spec):
    if (
        record.survey_id != spec["survey_id"]
        or record.survey_version != spec["survey_version"]
    ):
        raise ValueError("Survey ID or version differs from the selected HTML.")


def check_order(order, allowed, shuffled):
    return (
        (len(order) == len(allowed) and set(order) == set(allowed))
        if shuffled
        else order == allowed
    )


def _matches(condition, answers):
    if "always" in condition:
        return condition["always"]
    key = condition["key"]
    if key not in answers:
        return False
    compare = {
        "==": operator.eq,
        "!=": operator.ne,
        ">": operator.gt,
        ">=": operator.ge,
        "<": operator.lt,
        "<=": operator.le,
        "in": lambda x, y: x in y,
        "not in": lambda x, y: x not in y,
    }
    return compare[condition["op"]](answers[key], condition["value"])


def check_session(s, spec):
    _identity(s, spec)
    start = _time(s.started_at)
    complete = s.status == "completed"
    if complete != (s.completed_at is not None) or complete != (
        s.current_question is None
    ):
        raise ValueError("Session status disagrees with the completion time or cursor.")
    if s.completed_at and _time(s.completed_at) < start:
        raise ValueError("Completion precedes the start time.")
    plan = spec["plan"]
    questions = plan["questions"]
    expected = list(plan["names"])
    for block in plan["blocks"]:
        i = expected.index(block[0])
        actual = s.question_order[i : i + len(block)]
        if not check_order(actual, block, True):
            raise ValueError("Invalid randomized question block.")
        expected[i : i + len(block)] = actual
    if s.question_order != expected:
        raise ValueError("Invalid question order.")
    choices = {
        name: q["question_options"]
        for name, q in questions.items()
        if "question_options" in q
    }
    if s.option_order.keys() != choices.keys() or any(
        not check_order(s.option_order[name], opts, name in plan["shuffle"])
        for name, opts in choices.items()
    ):
        raise ValueError("Invalid displayed option order.")

    # Replay the exact realized order and verify that completion and the draft
    # cursor are reachable using only already accepted answers.
    answered = {}
    pos = 0
    while pos < len(expected):
        name = expected[pos]
        q = questions[name]
        jump = next(
            (r for r in q["before"] if _matches(r["condition"], answered)), None
        )
        if jump is None:
            if name not in s.answers:
                break
            value = s.answers[name]
            if not valid_recorded_answer(q, value):
                raise ValueError(f"Invalid answer for {name}.")
            answered[name] = value
            jump = next(
                (r for r in q["after"] if _matches(r["condition"], answered)), None
            )
        if jump is None:
            pos += 1
        else:
            pos = (
                expected.index(jump["target"])
                if jump["target"] is not None
                else len(expected)
            )
    cursor = expected[pos] if pos < len(expected) else None
    if cursor != s.current_question or answered.keys() != s.answers.keys():
        raise ValueError("Answers or current position disagree with the survey route.")
    if s.draft is not None and (
        cursor is None or not valid_recorded_answer(questions[cursor], s.draft, draft=True)
    ):
        raise ValueError("Invalid draft at the current position.")


def parse_archive(path, data=None):
    try:
        if data is None:
            return Archive.model_validate_json(path.read_bytes())
        return Archive.model_validate(data)
    except ValidationError as exc:
        issues = [
            f"{'.'.join(map(str, item['loc']))}: {item['msg']}"
            for item in exc.errors(include_input=False)
        ]
        raise ValueError(f"{path.name}: " + "; ".join(issues)) from exc


def read_archive(path, spec):
    archive = parse_archive(path)
    validate_archive(archive, spec)
    return archive


def validate_archive_header(archive):
    if len(archive.sessions) != archive.session_count:
        raise ValueError("Archive session count differs from its contents.")
    _time(archive.exported_at)
    if any((s.survey_id, s.survey_version) != (archive.survey_id, archive.survey_version)
           for s in archive.sessions):
        raise ValueError("Session survey ID or version differs from the archive header.")


def validate_archive(archive, spec):
    """Validate identity, execution state and answers against the immutable survey."""
    if archive.schema_version != spec["runtime_version"]:
        raise ValueError("Archive schema version differs from the HTML runtime.")
    validate_archive_header(archive)
    _identity(archive, spec)
    for session in archive.sessions:
        try:
            check_session(session, spec)
        except ValueError as exc:
            raise ValueError(f"Session {session.session_id}: {exc}") from exc


def check_upload(data, spec):
    """Check a sync upload one session at a time, so a bad one can't block the rest.

    Return the valid sessions, and a session_id and reason for each of the others. Raise
    ValueError if the upload itself is wrong or its sessions can't be told apart.
    """
    records = data["sessions"]
    if data.get("session_count") != len(records):
        raise ValueError("Archive session count differs from its contents.")
    header = Archive.model_validate({**data, "sessions": [], "session_count": 0})
    validate_archive(header, spec)
    ids = [r.get("session_id") if isinstance(r, dict) else None for r in records]
    TypeAdapter(list[SessionID]).validate_python(ids, strict=True)
    if len(set(ids)) != len(ids):
        raise ValueError("Archive repeats a session ID.")
    accepted, rejected = [], []
    for session_id, record in zip(ids, records):
        try:
            session = Session.model_validate(record)
            if session.status != "completed":
                raise ValueError("The interview isn't complete.")
            check_session(session, spec)
        except ValidationError as exc:
            # Name the field only. The value may be a respondent's answer.
            issue = exc.errors(include_input=False)[0]
            field = ".".join(map(str, issue["loc"]))
            reason = f"{field}: {issue['msg']}"
        except ValueError as exc:
            reason = str(exc)
        except (TypeError, KeyError, OverflowError, RecursionError):
            reason = "Invalid interview."
        else:
            accepted.append(session)
            continue
        rejected.append({"session_id": session_id, "reason": reason})
    return accepted, rejected


def human_results(survey, sessions):
    from edsl.results import Results

    rows = []
    for s in sessions:
        entries = {}
        for name in s.question_order:
            presented = name in s.answers
            entry = {"question_presented": presented, "answer": s.answers.get(name)}
            if presented and name in s.option_order:
                entry["question_options"] = s.option_order[name]
            entries[name] = entry
        rows.append(
            {
                "response_uuid": s.session_id,
                "response_json_string": json.dumps(entries),
                "agent_traits_json_string": json.dumps(
                    {"fieldworker_id": s.fieldworker_id}
                ),
            }
        )
    results = Results.from_human_responses(survey, rows, decode_files=False)
    for result, s in zip(results, sessions):
        result.metadata.update(
            s.model_dump(
                include={
                    "session_id",
                    "survey_id",
                    "survey_version",
                    "started_at",
                    "completed_at",
                    "fieldworker_id",
                }
            )
        )
        result.metadata["offline_session_sha256"] = digest(s.model_dump())
        order = [name for name in s.question_order if name in s.answers]
        randomization = result.data["randomization"]
        randomization.update(
            exposure_order=order, exposure_order_basis="offline_question_order"
        )
        for name in order:
            randomization["exposure_events"][name]["answered"] = True
    return results
