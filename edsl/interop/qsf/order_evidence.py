"""Review a Qualtrics display-order export without importing respondent data."""

from collections import Counter
import csv
from pathlib import Path

from .choice_layouts import _ids


def _columns(headers, tag, ids):
    """Only admit uniquely named columns for the entire source pair."""
    prefix = tag + "_do_"
    expected = [prefix + key for key in ids]
    found = [name for name in headers if name.startswith(prefix)]
    if not found:
        return None
    if sorted(found) != sorted(expected) or tag + "_do" in headers:
        raise ValueError("Ambiguous or incomplete display-order columns")
    return tuple(headers.index(name) for name in expected)


def _position(row, indexes):
    pair = tuple(row[i].strip() for i in indexes)
    if pair == ("", ""):
        return None
    if pair in (("1", "2"), ("2", "1")):
        return pair[0] == "2"
    raise ValueError("Expected both ranks 1 and 2 or two blank display positions")


def review_choice_orders(data, layouts, path):
    """Summarize observed orders and return eligible proposals without modifying the survey.

    Two items have exactly two permutations. Require both as well as all four
    combinations with an independently varying, known full shuffle on the same
    records. This checks for a shared reversal and a mistaken column mapping.
    For full sequences, check the declared order against a known shuffle.
    """
    questions = [e["Payload"] for e in data["SurveyElements"] if e["Element"] == "SQ"]
    tags = Counter(str(q.get("DataExportTag") or "").casefold() for q in questions)
    qids = Counter(q.get("QuestionID") for q in questions)
    from .display_sequences import csv_sequences, sav_sequences

    if Path(path).suffix.lower() == ".sav":
        return sav_sequences(questions, layouts, tags, qids, path)
    targets, controls = {}, {}
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream, strict=True)
        headers = [s.strip().casefold() for s in next(reader, [])]
        if not headers:
            raise ValueError("Empty order evidence CSV")
        for question in questions:
            tag = str(question.get("DataExportTag") or "").casefold()
            qid = question.get("QuestionID")
            ids = _ids(question.get("ChoiceOrder"))
            policy = question.get("Randomization")
            if (
                not qid
                or not tag
                or tags[tag] != 1
                or qids[qid] != 1
                or not ids
                or len(ids) != 2
                or not all(i.isdecimal() for i in ids)
                or not isinstance(question.get("Choices"), dict)
                or set(ids) != question["Choices"].keys()
                or len(set(ids)) != 2
                or not isinstance(policy, dict)
                or policy.keys() - {"Type", "Advanced", "TotalRandSubset"}
                or policy.get("TotalRandSubset") not in ("", None)
                or policy.get("Advanced") is not None
                or question.get("DynamicChoices")
                or question.get("DynamicChoicesData")
            ):
                continue
            # A previously confirmed target must never become its own
            # comparison or corroborate a different missing question.
            target = qid in layouts
            if not target and policy.get("Type") != "All":
                continue
            try:
                columns = _columns(headers, tag, ids)
            except ValueError:
                if target:
                    raise
                continue  # An incomplete comparison cannot corroborate a shuffle.
            if columns:
                (targets if target else controls)[qid] = columns
        if not targets:
            sequences = csv_sequences(questions, layouts, tags, qids, headers, reader)
            if sequences is not None:
                return sequences
            from .matrix_coverage import review_matrix_coverage

            return review_matrix_coverage(
                questions, layouts, tags, qids, headers, reader
            ), {}
        counts = {qid: Counter() for qid in targets}
        joint = {qid: {key: Counter() for key in controls} for qid in targets}
        invalid = set()
        for row in reader:
            if not row:
                continue
            if len(row) != len(headers):
                raise ValueError("Inconsistent order evidence CSV row length")
            known = {}
            for key, indexes in controls.items():
                if key not in invalid:
                    try:
                        known[key] = _position(row, indexes)
                    except ValueError:
                        invalid.add(key)
            for qid, indexes in targets.items():
                pos = _position(row, indexes)
                counts[qid][pos] += 1
                if pos is not None:
                    for key, other in known.items():
                        if other is not None:
                            joint[qid][key][pos, other] += 1

    evidence, proposals = {}, {}
    for qid, count in counts.items():
        supplied = layouts[qid]["randomization"] or {}
        if supplied.get("Type") == "None" and count[True]:
            raise ValueError(f"{qid} recorded ranks contradict the supplied fixed layout")
        evidence[qid] = dict(
            declared=count[False],
            reversed=count[True],
            blank=count[None],
            comparison=None,
        )
        comparisons = [
            (sum(cells.values()), key)
            for key, cells in joint[qid].items()
            if key not in invalid and len(cells) == 4
        ]
        if comparisons:
            size, key = max(comparisons)
            evidence[qid]["comparison"] = dict(question_id=key, joint_observations=size)
            if size >= 30 and not supplied:
                proposals[qid] = dict(
                    choice_ids=list(layouts[qid]["choice_ids"]),
                    randomization={"Type": "All"},
                )
    return evidence, proposals
