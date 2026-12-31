"""Use raw Qualtrics matrix responses to check row coverage, never row order."""

import json

from .choice_layouts import _ids


def _import_id(value):
    try:
        metadata = json.loads(value)
    except ValueError:
        return None
    if isinstance(metadata, dict) and isinstance(metadata.get("ImportId"), str):
        return metadata["ImportId"]


def _static_scale(raw):
    """Accept only plain, single-answer scales with unmodified numeric codes."""
    if raw.get("QuestionType") != "Matrix" or not (
        raw.get("Selector") == "Bipolar"
        or (raw.get("Selector") == "Likert" and raw.get("SubSelector") == "SingleAnswer")
    ):
        return False
    if any(raw.get(k) for k in (
        "RecodeValues", "ChoiceDataExportTags", "DynamicAnswers", "DynamicAnswersData",
        "CarryForwardChoices", "CarryForwardAnswers",
    )):
        return False
    answers = raw.get("Answers")
    return (
        isinstance(answers, dict) and len(answers) >= 2
        and all(isinstance(k, str) and k.isdecimal() for k in answers)
        and isinstance(raw.get("QuestionText"), str) and raw["QuestionText"].strip()
        and all(isinstance(row, dict) and set(row) == {"Display"}
                and isinstance(row["Display"], str) and row["Display"].strip()
                for row in raw["Choices"].values())
    )


def _bind(raw, ids, headers, labels, imports):
    tag = raw["DataExportTag"].casefold()
    qid = raw["QuestionID"]
    names = {f"{tag}_{k}" for k in ids}
    keys = {f"{qid}_{k}" for k in ids}
    tags = [h for h in headers if h.startswith(tag + "_")]
    found = [key for key in imports if key and key.startswith(qid + "_")]
    if sorted(tags) != sorted(names) or sorted(found) != sorted(keys):
        raise ValueError(f"{qid} needs unique matching matrix tags and ImportIds")
    columns = {}
    for key in ids:
        i = headers.index(f"{tag}_{key}")
        label = raw["QuestionText"] + " - " + raw["Choices"][key]["Display"]
        if imports[i] != f"{qid}_{key}" or labels[i] != label:
            raise ValueError(f"{qid} matrix column does not match its source row")
        columns[key] = i
    return columns


def review_matrix_coverage(questions, layouts, tags, qids, headers, reader):
    """Check the minimum simultaneous rows needed by each matching matrix."""
    targets = {}
    for raw in questions:
        qid = raw.get("QuestionID")
        tag = str(raw.get("DataExportTag") or "").casefold()
        if (qid in layouts and tag and tags[tag] == qids[qid] == 1
                and _static_scale(raw)
                and any(f"{tag}_{key}" in headers for key in layouts[qid]["choice_ids"])):
            targets[qid] = raw
    if not targets:
        raise ValueError("No unique missing two-item layout or static matrix matched the order evidence")
    labels, metadata = next(reader, []), next(reader, [])
    if len(labels) != len(headers) or len(metadata) != len(headers):
        raise ValueError("Expected three Qualtrics matrix header rows")
    imports = [_import_id(cell) for cell in metadata]
    checks, coverage = {}, {}
    for qid, raw in targets.items():
        ids = layouts[qid]["choice_ids"]
        columns = _bind(raw, ids, headers, labels, imports)
        policy = layouts[qid]["randomization"] or {}
        advanced = policy.get("Advanced") or {}
        hidden = set(_ids(advanced.get("Undisplayed", [])))
        pool = set(_ids(advanced.get("RandomSubSet", [])))
        slots = _ids(advanced.get("FixedOrder", [])).count("{~SubSet~}")
        checks[qid] = columns, hidden, pool, slots
        coverage[qid] = dict(
            rows=len(ids), complete=0, partial=0, blank=0,
            max_answered_together=0, order_observed=False,
        )
    for row in reader:
        if not row:
            continue
        if len(row) != len(headers):
            raise ValueError("Inconsistent matrix response CSV row length")
        for qid, (columns, hidden, pool, slots) in checks.items():
            answered = set()
            for key, i in columns.items():
                value = row[i].strip()
                if value:
                    if value not in targets[qid]["Answers"]:
                        raise ValueError(f"{qid} has an unknown matrix answer code")
                    answered.add(key)
            if answered & hidden or len(answered & pool) > slots:
                raise ValueError(f"{qid} supplied layout cannot show the answered rows together")
            counts = coverage[qid]
            n = len(answered)
            counts["complete" if n == len(columns) else "partial" if n else "blank"] += 1
            counts["max_answered_together"] = max(counts["max_answered_together"], n)
    return coverage
