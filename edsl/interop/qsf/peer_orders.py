"""Evidence for response orders from comparable questions in the same survey."""

from collections import Counter, defaultdict
import json
import re

from .questions import display


def _pool(block, questions):
    """Only full shuffles of a contiguous group following fixed instructions."""
    options = block.get("Options") or {}
    if not isinstance(options, dict) or options.get("RandomizeQuestions") != "Advanced":
        return
    settings = options.get("Randomization")
    if not isinstance(settings, dict) or settings.get("EvenPresentation") not in (None, False):
        return
    layout = settings.get("Advanced")
    if not isinstance(layout, dict) or any(
        layout.get(k) for k in ("RandomSubSet", "Undisplayed", "ScaleReversal", "TotalRandSubset")
    ):
        return
    pool = layout.get("RandomizeAll")
    if not isinstance(pool, list) or len(pool) < 3 or not all(isinstance(k, str) for k in pool):
        return
    elements = list(block.get("BlockElements") or [])
    if not all(isinstance(e, dict) for e in elements):
        return
    if elements and elements[-1] == {"Type": "Page Break"}:
        elements.pop()
    if any(e.get("Type") != "Question" or e.get("SkipLogic") for e in elements):
        return
    ids = [e.get("QuestionID") for e in elements]
    if not all(isinstance(k, str) for k in ids):
        return
    prefix = ids[:-len(pool)]
    if (
        ids[-len(pool):] != pool or any(questions.get(k, {}).get("QuestionType") != "DB" for k in prefix)
        or layout.get("FixedOrder") != prefix + ["{~Randomized~}"] * len(pool)
    ):
        return
    return tuple(pool)


def _fixed(q):
    if "Randomization" not in q:
        return True
    policy = q["Randomization"]
    return (
        isinstance(policy, dict) and policy.get("Type") == "None"
        and not any(value for key, value in policy.items() if key != "Type")
    )


def _signature(q, *, scale=False):
    ignored = {"QuestionID", "DataExportTag", "QuestionText_Unsafe", "Randomization"}
    if scale:
        ignored.update(("QuestionText", "QuestionDescription", "RecodeValues"))
    return json.dumps({k: v for k, v in q.items() if k not in ignored}, sort_keys=True)


def _numbered(rows):
    first = rows[0]
    if (
        len(rows) < 5 or first.get("QuestionType") != "MC" or first.get("Selector") != "SAHR"
        or not isinstance(first.get("Choices"), dict) or len(first["Choices"]) < 5
        or len({_signature(q, scale=True) for q in rows}) != 1
    ):
        return False
    # The numbers must be visible. Option IDs and recodes alone do not
    # establish position, particularly for reverse-scored items.
    choices = first["Choices"]
    order = first.get("ChoiceOrder")
    if not isinstance(order, list) or len(order) != len(choices) or set(map(str, order)) != set(choices):
        return False
    for rank, cid in enumerate(order, 1):
        choice = choices[str(cid)]
        if not isinstance(choice, dict) or set(choice) != {"Display"}:
            return False
        text = choice["Display"]
        if not isinstance(text, str) or not re.match(rf"^{rank}\s+\S", display(text)):
            return False
    return True


def _all(policy):
    return (
        isinstance(policy, dict) and policy.get("Type") == "All"
        and not any(v for k, v in policy.items() if k != "Type")
    )


def _plain_axis(q, field, order):
    entries, ids = q.get(field), q.get(order)
    if (not isinstance(entries, dict) or not isinstance(ids, list) or len(ids) < 2
            or sorted(map(str, ids)) != sorted(entries)):
        return
    labels = []
    for key in ids:
        item = entries[str(key)]
        if (not isinstance(item, dict) or set(item) != {"Display"}
                or not isinstance(item["Display"], str) or "$" in item["Display"]):
            return
        labels.append((str(key), display(item["Display"])))
    if all(label for _, label in labels) and len({label for _, label in labels}) == len(ids):
        return tuple(labels)


def _plain(q):
    visibility = q.get("DataVisibility") or {}
    return isinstance(visibility, dict) and not visibility.get("Hidden") and not any(q.get(k) for k in (
        "ChoiceDisplayLogic", "DisplayLogic", "InPageDisplayLogic", "DynamicChoices",
        "DynamicAnswers", "DynamicChoicesData", "DynamicAnswersData", "ChoiceRandomization",
        "AnswerRandomization", "SkipLogic", "Language",
    ))


def _quiz_bank(q):
    """Separate increasing numeric sequences from text choices within a graded quiz."""
    if (q.get("QuestionType") != "MC" or q.get("Selector") != "SAVR"
            or q.get("SubSelector") != "TX" or not _plain(q)):
        return
    labels = _plain_axis(q, "Choices", "ChoiceOrder")
    grades = q.get("GradingData")
    if (not labels or len(labels) < 3 or not isinstance(grades, list) or len(grades) != 1
            or not isinstance(grades[0], dict) or not isinstance(grades[0].get("Grades"), dict) or not grades[0]["Grades"]
            or str(grades[0].get("ChoiceID")) not in q["Choices"]):
        return
    if all(not re.search(r"\d", text) for _, text in labels):
        return "text"
    matches = [re.fullmatch(r"(\d+)(?:st|nd|rd|th|[-–]\d+)?", text) for _, text in labels]
    if all(matches) and len({re.sub(r"\d+(?:st|nd|rd|th)?", "", text) for _, text in labels}) == 1:
        starts = [int(m[1]) for m in matches]
        if starts == sorted(set(starts)):
            return "numeric"


def _shuffle_evidence(blocks, definitions, targets):
    """Suggest full shuffles only. Never modify a missing policy or draw a plan."""
    from .choice_layouts import _missing

    def compatible(key):
        q = definitions[key]
        return _missing(q) and not any(q["Randomization"].get(flag)
                                      for flag in ("EvenPresentation", "ConsistentScaleReversal"))

    groups = defaultdict(list)
    evidence = {}
    for block, ids in blocks:
        options = block.get("Options") or {}
        if not isinstance(options, dict) or options.get("Looping") not in (None, "None"):
            continue
        mode = options.get("RandomizeQuestions")
        if mode == "RandomWithXPerPage" and targets.intersection(ids):
            # A contrast within a quiz is stronger than simply counting shuffled questions.
            banks = {k: _quiz_bank(definitions[k]) for k in ids}
            if not all(banks.values()) or len({len(definitions[k]["Choices"]) for k in ids}) != 1:
                continue
            text = [k for k in ids if banks[k] == "text"]
            numeric = [k for k in ids if banks[k] == "numeric"]
            if len(text) < 5 or len(numeric) < 3 or not all(
                "Randomization" in definitions[k] and _fixed(definitions[k]) for k in numeric
            ):
                continue
            for k in sorted(targets.intersection(text)):
                peers = [j for j in text if j != k]
                witnesses = [j for j in peers if _all(definitions[j].get("Randomization"))]
                if len(witnesses) >= 4 and all(j in witnesses or compatible(j) for j in peers):
                    evidence[k] = dict(kind="graded_text_choices", witnesses=witnesses, fixed_controls=numeric)
        elif mode in ("false", False, None):
            # Compare the same sequence of unconditional grids across parallel blocks.
            matrices = []
            for k in ids:
                q = definitions[k]
                if (q.get("QuestionType") != "Matrix" or q.get("Selector") != "Likert"
                        or q.get("SubSelector") != "SingleAnswer" or not _plain(q)):
                    continue
                rows = _plain_axis(q, "Choices", "ChoiceOrder")
                scale = _plain_axis(q, "Answers", "AnswerOrder")
                if rows and scale:
                    matrices.append((k, (rows, scale)))
            if len(matrices) >= 2 and len(set(bank for _, bank in matrices)) == len(matrices):
                groups[tuple(bank for _, bank in matrices)].append([k for k, _ in matrices])

    for copies in groups.values():
        if len(copies) < 3:
            continue
        for column in zip(*copies):
            wanted = targets.intersection(column)
            if not wanted:
                continue
            controls = [k for block in copies for k in block if k not in column]
            if not all(_all(definitions[k].get("Randomization")) for k in controls):
                continue
            for k in sorted(wanted):
                peers = [j for j in column if j != k]
                witnesses = [j for j in peers if _all(definitions[j].get("Randomization"))]
                if witnesses and all(j in witnesses or compatible(j) for j in peers):
                    evidence[k] = dict(kind="parallel_shuffled_grids", witnesses=witnesses,
                                       shuffled_controls=controls)
    return evidence


def _write_in_grid(q):
    """Group comparable checkbox grids by their single final write-in label."""
    if (q.get("QuestionType") != "Matrix" or q.get("Selector") != "Likert"
            or q.get("SubSelector") != "MultipleAnswer" or not _plain(q)):
        return
    choices, order = q.get("Choices"), q.get("ChoiceOrder")
    if (not isinstance(choices, dict) or not isinstance(order, list) or len(order) < 4
            or sorted(map(str, order)) != sorted(choices)):
        return
    labels = []
    for i, key in enumerate(order):
        row = choices[str(key)]
        if not isinstance(row, dict) or not isinstance(row.get("Display"), str) or "$" in row["Display"]:
            return
        if i == len(order) - 1:
            if (row.get("TextEntry") not in (True, "true")
                    or row.keys() - {"Display", "TextEntry", "InputHeight", "InputWidth"}):
                return
        elif set(row) != {"Display"}:
            return
        labels.append(display(row["Display"]).casefold().rstrip(":").strip())
    answers = q.get("Answers")
    if not isinstance(answers, dict) or len(answers) != 1:
        return
    column = next(iter(answers.values()))
    if not isinstance(column, dict) or not isinstance(column.get("Display"), str):
        return
    heading = display(column["Display"])
    if heading and "$" not in heading and all(labels) and len(set(labels)) == len(labels):
        return heading, labels[-1]


def _write_in_evidence(blocks, definitions, targets, questions):
    from .choices import matrix_row_layout

    groups = defaultdict(list)
    for _, keys in blocks:
        for key in keys:
            label = _write_in_grid(definitions[key])
            if label:
                groups[label].append(key)
    result = {}
    for keys in groups.values():
        if len(keys) < 3 or not targets.intersection(keys):
            continue
        pinned = set()
        fixed = set()
        for key in keys:
            q = definitions[key]
            ids = list(map(str, q["ChoiceOrder"]))
            if key not in questions:
                continue
            if _fixed(q):
                fixed.add(key)
                continue
            layout = matrix_row_layout(questions[key], q)
            if layout and layout[1] == {ids[-1]} and layout[0][-1] == ids[-1] and set(layout[0]) == set(ids):
                pinned.add(key)
        for key in targets.intersection(keys):
            # We know the missing setting used Advanced. A plain fixed grid
            # is a useful control, but cannot establish an advanced layout.
            policy = definitions[key].get("Randomization")
            if not isinstance(policy, dict) or policy.get("Type") != "Advanced":
                continue
            others = set(keys) - {key}
            if len(others & pinned) >= 2 and others <= pinned | fixed:
                result[key] = dict(kind="pinned_write_in", witnesses=sorted(others & pinned),
                                   fixed_controls=sorted(others & fixed))
    return result


def _proposal(ids, kind):
    if kind == "pinned_write_in":
        return dict(Type="Advanced", Advanced=dict(
            FixedOrder=["{~Randomized~}"] * (len(ids) - 1) + ids[-1:],
            RandomizeAll=ids[:-1], RandomSubSet=[], Undisplayed=[], TotalRandSubset=0,
        ))
    return {"Type": "All" if kind in ("graded_text_choices", "parallel_shuffled_grids") else "None"}


def peer_order_evidence(data, placements, targets, *, questions=None):
    """Return witnesses only. Do not use the target's policy as evidence."""
    definitions = {}
    blocks = []
    for e in data["SurveyElements"]:
        raw = e.get("Payload")
        if e.get("Element") == "SQ" and isinstance(raw, dict):
            key = e.get("PrimaryAttribute")
            if not isinstance(key, str) or key in definitions or raw.get("QuestionID", key) != key or raw.get("QuestionJS"):
                return {}
            definitions[key] = raw
        if e.get("Element") == "BL":
            if not isinstance(raw, (dict, list)):
                return {}
            blocks.extend(raw.values() if isinstance(raw, dict) else raw)
    if not all(isinstance(b, dict) and isinstance(b.get("ID"), str) for b in blocks):
        return {}
    block_ids = [b.get("ID") for b in blocks]
    if len(set(block_ids)) != len(block_ids):
        return {}
    occurrences = Counter(
        item.get("QuestionID") for b in blocks for item in b.get("BlockElements") or []
        if isinstance(item, dict) and item.get("Type") == "Question" and isinstance(item.get("QuestionID"), str)
    )
    comparable = []
    matrices = defaultdict(list)
    evidence = {}
    for block in blocks:
        if block.get("Type") == "Trash" or placements.get(block.get("ID")) != 1:
            continue
        items = block.get("BlockElements") or []
        if all(isinstance(e, dict) and e.get("Type") in ("Question", "Page Break")
               and not e.get("SkipLogic") for e in items):
            ids = [e.get("QuestionID") for e in items if e["Type"] == "Question"]
            if ids and all(isinstance(k, str) and occurrences[k] == 1 and k in definitions for k in ids):
                comparable.append((block, ids))
        pool = _pool(block, definitions)
        if not pool or any(occurrences[k] != 1 or k not in definitions for k in pool):
            continue
        rows = [definitions[k] for k in pool]
        if any(q.get(key) for q in rows for key in (
            "ChoiceDisplayLogic", "DisplayLogic", "InPageDisplayLogic", "DynamicChoices", "DynamicAnswers",
            "DynamicChoicesData", "DynamicAnswersData", "ChoiceRandomization", "AnswerRandomization",
        )):
            continue
        if all(q.get("QuestionType") == "Matrix" and q.get("Selector") == "Likert"
               and q.get("SubSelector") == "SingleAnswer" for q in rows):
            matrices[tuple(map(_signature, rows))].append(pool)
        elif targets.intersection(pool) and _numbered(rows):
            for k in sorted(targets.intersection(pool)):
                others = [j for j in pool if j != k]
                if all(_fixed(definitions[j]) for j in others):
                    evidence[k] = dict(kind="numbered_scale", witnesses=others)
    for copies in matrices.values():
        if len(copies) < 4:
            continue
        for pool in copies:
            for k in sorted(targets.intersection(pool)):
                others = [p for p in copies if p != pool]
                if all(
                    "Randomization" in definitions[j] and _fixed(definitions[j])
                    for p in copies for j in p if j != k
                ):
                    evidence[k] = dict(
                        kind="repeated_matrices", witnesses=[p[pool.index(k)] for p in others]
                    )
    evidence.update(_shuffle_evidence(comparable, definitions, targets))
    if questions is not None:
        evidence.update(_write_in_evidence(comparable, definitions, targets, questions))
    return evidence


def propose_peer_orders(data, placements, layouts, *, questions):
    """Keep absent policies unresolved until an author confirms the proposal."""
    candidates = set()
    for element in data["SurveyElements"]:
        key = element.get("PrimaryAttribute")
        if element.get("Element") != "SQ" or key not in layouts or layouts[key]["randomization"] is not None:
            continue
        policy = element["Payload"]["Randomization"]
        if not policy.get("EvenPresentation") and not policy.get("ConsistentScaleReversal"):
            candidates.add(key)
    evidence = peer_order_evidence(data, placements, candidates, questions=questions) if candidates else {}
    proposals = {}
    for key, row in evidence.items():
        ids = layouts[key]["choice_ids"].copy()
        proposals[key] = dict(choice_ids=ids, randomization=_proposal(ids, row["kind"]))
    return evidence, proposals
