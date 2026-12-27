"""Notices a run prints to stderr, whatever its ``verbose`` setting."""

from __future__ import annotations

import sys
from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Optional

_silenced: ContextVar[bool] = ContextVar("failed_answers_silenced", default=False)
MAX_GROUPS = 10


@contextmanager
def silence_failed_answers():
    """For callers that report the failures themselves, such as ``ep run``."""
    token = _silenced.set(True)
    try:
        yield
    finally:
        _silenced.reset(token)


def notify(message: Optional[str]) -> None:
    if message:
        print(message, file=sys.stderr, flush=True)


def _reason(result, name: str) -> str:
    raw = result.get("raw_model_response") or {}
    failure = (raw.get(f"{name}_response_metadata") or {}).get("failure") or {}
    comment = (result.get("comments_dict") or {}).get(f"{name}_comment")
    message = failure.get("message") or comment or failure.get("code")
    if not message:
        return "The answer did not pass validation."
    message = " ".join(str(message).split())
    if len(message) > 200:
        message = message[:197] + "..."
    causes = failure.get("caused_by")
    return f"{message} (caused by {', '.join(causes)})" if causes else message


def _skipped(result, name: str) -> bool:
    """Some runs record a question skipped by survey logic only in its comment."""
    comment = (result.get("comments_dict") or {}).get(f"{name}_comment")
    return comment in ("Question skipped.", "Task was skipped.")


def failed_answers_message(results, job_uuid: Optional[str] = None) -> Optional[str]:
    """Say how many answers failed, for which models and why, or return None."""
    health = results.answer_health()
    failed = [
        row
        for row in health
        if row["status"] == "failed"
        and not _skipped(results[row["result_index"]], row["question_name"])
    ]
    if not failed:
        return None
    groups = Counter(
        (row["model"], _reason(results[row["result_index"]], row["question_name"]))
        for row in failed
    )
    interviews = len({row["result_index"] for row in failed})
    lines = [
        f"WARNING: {len(failed)} of {len(health)} answers failed, "
        f"in {interviews} of {len(results)} interviews:"
    ]
    lines += [
        f"  {model}: {count} failed. {reason}"
        for (model, reason), count in groups.most_common(MAX_GROUPS)
    ]
    if len(groups) > MAX_GROUPS:
        lines.append(f"  ... and {len(groups) - MAX_GROUPS} more kinds of failure.")
    lines.append(
        "Failed answers are usually blank. Exclude or rerun them before scoring or "
        "summarizing. List them with results.answer_health()."
    )
    if job_uuid:
        lines.append(f"Full error report: ep jobs errors {job_uuid}")
    return "\n".join(lines)


def notify_failed_answers(results) -> None:
    """Print the failures. A problem with the notice must not lose the results."""
    # Background runs return Results that have no answers yet.
    if results is None or not getattr(results, "completed", True) or _silenced.get():
        return
    try:
        message = failed_answers_message(results, getattr(results, "job_uuid", None))
    except Exception:
        return
    notify(message)
