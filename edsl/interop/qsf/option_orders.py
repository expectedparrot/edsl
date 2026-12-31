"""Keep shuffled question order separate from answer order, recodes and grades."""

from .choices import simple_order
from .peer_orders import _plain, _plain_axis, _pool


def _codes(question, ids):
    values = question.get("RecodeValues") or {}
    if not isinstance(values, dict) or values.keys() - set(ids):
        return
    if any(type(v) not in (str, int, float) for v in values.values()):
        return
    return [str(values.get(k, k)) for k in ids]


def _grade(question, ids):
    grades = question.get("GradingData")
    if not isinstance(grades, list) or len(grades) != 1:
        return
    entry, = grades
    if (not isinstance(entry, dict) or entry.keys() - {"ChoiceID", "Grades", "index"}
            or str(entry.get("ChoiceID")) not in ids):
        return
    points = entry.get("Grades")
    if (isinstance(points, dict) and points
            and all(k and type(v) in (str, int, float) for k, v in points.items())):
        return str(entry["ChoiceID"]), points


def choice_scoring(report, raw, duplicates):
    """Local lookup for single-choice answers with explicit recodes or one graded key."""
    result = {}
    items = {q.question_name: q for q in report.survey.questions}
    for row in report.questions:
        qid = row["qid"]
        q = raw.get(qid, {})
        if (qid in duplicates or q.get("QuestionType") != "MC" or q.get("Selector") not in ("SAHR", "SAVR")
                or not (q.get("RecodeValues") or q.get("GradingData")) or len(row["edsl_names"]) != 1
                or q.get("DynamicChoices") or q.get("DynamicChoicesData")):
            continue
        axis = _plain_axis(q, "Choices", "ChoiceOrder")
        if not axis:
            continue
        name, = row["edsl_names"]
        item = items.get(name)
        ids = [cid for cid, _ in axis]
        codes = _codes(q, ids)
        grade = _grade(q, ids)
        if (item is None or not codes or (q.get("GradingData") and not grade)
                or item.question_type != "multiple_choice"
                or item.question_options != [label for _, label in axis]):
            continue
        result[name] = {
            label: dict(choice_id=cid, recode=code, grades=grade[1].copy() if grade and grade[0] == cid else {})
            for (cid, label), code in zip(axis, codes)
        }
    return result


def _graded(questions, ids, rows, missing, controls):
    """Require a common answer key format with each correct position represented."""
    signature, positions = None, set()
    for key in rows:
        q = questions[key]
        grade = _grade(q, ids)
        if not grade or q.get("RecodeValues") or not all(str(v) == "1" for v in grade[1].values()):
            return False
        if signature is None:
            signature = grade[1]
        if grade[1] != signature:
            return False
        if key in missing:
            continue
        fixed = key in controls
        if not simple_order(q.get("Randomization"), "None" if fixed else "All"):
            return False
        if not fixed:
            positions.add(grade[0])
    return positions == set(ids)


def _scale(questions, ids, rows, missing):
    """Check visible positions against both ascending and descending score keys."""
    forward = list(map(str, range(1, len(ids) + 1)))
    directions = []
    for key in rows:
        q = questions[key]
        if q.get("GradingData") or (key not in missing and "Randomization" in q
                                    and not simple_order(q["Randomization"], "None")):
            return False
        codes = _codes(q, ids)
        if not codes:
            return False
        if key not in missing:
            directions.append(codes)
    return directions.count(forward) >= 2 and directions.count(forward[::-1]) >= 2


def infer_option_orders(source, data, placements, layouts, evidence):
    """Require all gaps in one shuffled question pool with intact comparison items."""
    if not layouts or layouts.keys() != evidence.keys():
        return {}
    first = next(iter(layouts))
    kind = evidence[first]["kind"]
    if kind not in ("graded_text_choices", "numbered_scale") or not all(
        entry == evidence[first] for entry in evidence.values()
    ):
        return {}
    questions = {e["PrimaryAttribute"]: e["Payload"] for e in data["SurveyElements"] if e["Element"] == "SQ"}
    target = questions[first]
    ids = layouts[first]["choice_ids"]
    for block in source.blocks:
        if placements.get(block.id) != 1 or block.raw.get("Type") == "Trash":
            continue
        items = block.raw.get("BlockElements") or []
        keys = [e.get("QuestionID") for e in items if e.get("Type") == "Question"]
        if first not in keys:
            continue
        options = block.raw.get("Options") or {}
        if (not isinstance(options, dict) or options.get("Looping") not in (None, "None")
                or options.get("BlockVisibility") not in (None, "Expanded", "Collapsed")):
            return {}
        quiz = kind == "graded_text_choices"
        pool = keys if quiz else _pool(block.raw, questions)
        peers = evidence[first]["witnesses"]
        controls = evidence[first].get("fixed_controls", [])
        if not pool or set(pool) != set(peers) | set(controls) | layouts.keys():
            return {}
        for key in pool:
            q = questions[key]
            if (not _plain(q) or q.get("DefaultChoices") or q.get("ChoiceGroups")
                    or any(q.get(k) != target.get(k) for k in ("Validation", "Configuration", "ChoiceOrder"))
                    or (key in layouts and not simple_order(q.get("Randomization"), "Advanced"))):
                return {}
        if quiz:
            settings = options.get("Randomization") or {}
            if (not isinstance(settings, dict) or settings.get("EvenPresentation") is not False
                    or settings.get("Advanced") != {"QuestionsPerPage": 0}
                    or not _graded(questions, ids, pool, layouts, controls)):
                return {}
        elif not _scale(questions, ids, pool, layouts):
            return {}
        return {
            key: dict(block_id=block.id, witnesses=peers.copy(), fixed_controls=controls.copy(),
                      choice_ids=ids.copy(), randomization={"Type": "All" if quiz else "None"})
            for key in layouts
        }
    return {}
