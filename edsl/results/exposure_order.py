"""Interpret question presentation using recorded start times and flags."""

import re
from collections import defaultdict
from datetime import datetime, timezone

# Keep the fractional part separately so precision beyond microseconds survives.
_TIMESTAMP = re.compile(
    r"(\d{4}-\d\d-\d\d[T ]\d\d:\d\d:\d\d)(?:[.,](\d+))?(Z|[+-]\d\d:?\d\d)?"
)


def _start_instant(value):
    match = _TIMESTAMP.fullmatch(value) if isinstance(value, str) else None
    if not match:
        return None
    seconds, fraction, zone = match.groups()
    # HumanResponseEntry defines unqualified server timestamps as UTC.
    offset = "+00:00" if zone in ("Z", None) else zone
    if len(offset) == 5:
        offset = offset[:3] + ":" + offset[3:]
    if int(offset[1:3]) > 23 or int(offset[-2:]) > 59:
        return None
    try:
        whole_second = datetime.fromisoformat(seconds + offset).astimezone(timezone.utc)
    except (ValueError, OverflowError):
        return None
    return whole_second, (fraction or "").rstrip("0")


def recorded_exposure(row, question):
    """Use the recorded event first, falling back to the legacy entry per field."""
    events = (row.get("randomization") or {}).get("exposure_events") or {}
    event = events.get(question) or {}
    raw = row.get("raw_model_response") or {}
    flag = event.get("presented", raw.get(f"{question}_question_presented"))
    return {
        "presented": flag if isinstance(flag, bool) else None,
        "started_at": event.get("started_at", raw.get(f"{question}_started_at")),
    }


def presentation_order(events, questions):
    """Group equal starts. Only identify a first among a fully observed set."""
    times = defaultdict(list)
    not_shown = []
    unknown = []
    untimed = []
    for name in questions:
        event = events.get(name) or {}
        shown = event.get("presented")
        if shown is False:
            not_shown.append(name)
        elif shown is not True:
            unknown.append(name)
        else:
            instant = _start_instant(event.get("started_at"))
            if instant is None:
                untimed.append(name)
            else:
                times[instant].append(name)
    groups = [times[key] for key in sorted(times)]
    all_presented = None if unknown or not questions else True
    if not_shown:
        all_presented = False
    first = None
    if all_presented and not untimed and len(groups[0]) == 1:
        first = groups[0][0]
    return {
        "all_presented": all_presented,
        "first_question": first,
        "start_time_groups": groups,
        "not_presented": not_shown,
        "presentation_unknown": unknown,
        "without_usable_start": untimed,
    }


def recorded_menu(record, question):
    """Read either a human display record or a captured model prompt menu."""

    shown = recorded_exposure(record, question)["presented"]
    attributes = (record.get("question_to_attributes") or {}).get(question) or {}
    captured = (attributes.get("presentation") or {}).get("version") == 1
    if shown is False or (shown is not True and not captured):
        return None
    provenance = record.get("randomization") or {}
    menus = provenance.get("presented_options") or {}
    if question in menus:
        return menus[question]
    if captured:
        return attributes.get("question_options")
    return None
