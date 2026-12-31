"""One balanced reservation distributed over fixed runs of question slots."""

from dataclasses import replace
from itertools import groupby
import json

from ...surveys.qsf_parser import BlockElement
from .questions import make_name
from .randomization import QuestionDraw, position_list


def balanced_slots(block, layout, raw):
    """Cut the authored pages before expanding each uninterrupted sample run."""
    marker = "{~SubSet~}"
    slots = position_list(layout.get("FixedOrder"))
    pool = position_list(layout.get("RandomSubSet"))
    size = str(layout.get("QuestionsPerPage"))
    if (
        not raw or not isinstance(slots, list) or not isinstance(pool, list)
        or not all(isinstance(k, str) and (k == marker or k.isidentifier()) for k in slots + pool)
        or marker in pool
        or layout.get("RandomizeAll") or layout.get("Undisplayed")
        or not size.isascii() or not size.isdecimal()
        or not 1 < slots.count(marker) < len(pool)
        or str(layout.get("TotalRandSubset")) != str(slots.count(marker))
        or any(e.kind != "question" or e.raw.get("SkipLogic") for e in block.elements)
    ):
        return None
    elements = {e.question_id: e for e in block.elements}
    listed = [s for s in slots if s != marker] + pool
    if (
        len(elements) != len(block.elements) or len(listed) != len(elements)
        or set(listed) != elements.keys() or not elements.keys() <= raw.keys()
    ):
        return None
    for key in elements:
        question = raw[key]
        kind = question.get("QuestionType")
        if (
            kind not in ("DB", "Timing", "MC", "TE")
            or key in pool and kind == "Timing"
            or any(question.get(k) for k in (
                "DisplayLogic", "InPageDisplayLogic", "SkipLogic", "QuestionJS",
                "DynamicChoices", "DynamicChoicesData", "GradingData",
            ))
        ):
            return None
    try:
        size = int(size) or len(slots)
    except ValueError:
        return None
    expanded, runs = [], []
    visible = 0
    for first in range(0, len(slots), size):
        if first:
            expanded.append(BlockElement(kind="page_break", question_id=None, raw={"Type": "Page Break"}))
        before = visible
        for sampled, group in groupby(slots[first:first + size], key=lambda slot: slot == marker):
            fixed = list(group)
            if sampled:
                # The same pool is available to each run. Its slice of the
                # one reservation determines which copies can be displayed.
                runs.append((visible, len(fixed)))
                expanded.extend(elements[q] for q in pool)
                visible += len(pool)
            else:
                expanded.extend(elements[q] for q in fixed)
                visible += sum(raw[q].get("QuestionType") != "Timing" for q in fixed)
        if before == visible:
            if len(slots[first:first + size]) != 1:
                return None
            visible += 1  # The isolated timer has a standalone page message.
    if len(runs) < 2 or marker not in slots[:size]:
        return None
    return replace(block, elements=expanded), QuestionDraw(
        pool, slots.count(marker), balanced=True, fixed_page_slots=True, sample_runs=runs
    )


def emit_balanced_slots(compiler, node, block, draw, windows, guard, eligibility):
    """Reserve once. Shuffle within each run and skip all other candidates."""
    start = windows[0][0]
    names = [q.question_name for q in compiler.items[start:]]
    records = compiler.crosswalk[-sum(e.kind == "question" for e in block.elements):]
    standalone = {
        qid: name for (flow, owner, _, qid), name in compiler.standalone_timer_pages.items()
        if flow == node.id and owner == block.id
    }
    expected = [
        name for row in records
        for name in ([standalone[row["qid"]]] if row["qid"] in standalone else row["edsl_names"])
    ]
    if (
        eligibility or compiler.scripted
        or [r["qid"] for r in records] != [e.question_id for e in block.elements if e.kind == "question"]
        or any(
            len(row["edsl_names"]) != (0 if compiler.raw[row["qid"]]["QuestionType"] == "Timing" else 1)
            for row in records
        ) or expected != names
    ):
        compiler.report(block.id, "RandomizeQuestions", "Sample runs require one question per visible slot")
        return None
    pages = [[q.question_name for q in compiler.items[a:b]] for a, b in windows]
    audit = compiler.allocate_at_entry(node, guard, draw.qids, position=start, sample_size=draw.count)
    gate = audit["question"]
    offset = 0
    runs = []
    for index, (position, count) in enumerate(draw.sample_runs):
        candidates = names[position:position + len(draw.qids)]
        order = make_name("qsf_questions", block.id, compiler.names)
        compiler.question_plans.append(dict(
            kind="question_order", source_id=block.id, flow_id=node.id, name=order,
            questions=candidates, sample_size=len(candidates), slot_pages=pages,
            sample_gate=gate, sample_run=index,
        ))
        members = dict(zip(draw.qids, candidates, strict=True))
        for qid, name in members.items():
            # allocation_answer_template wraps the list in leading/trailing pipes.
            test = (
                "'{{ " + json.dumps(qid) + " in " + gate + '.answer.split("|")'
                + f"[{offset + 1}:{offset + count + 1}] if {gate} and {gate}.answer else false"
                + " }}' != 'True'"
            )
            compiler.rules.append((name, test))
            compiler.earlier_answers.pop(qid, None)
        runs.append(dict(order=order, offset=offset, count=count, members=members))
        offset += count
    audit.update(
        kind="balanced_slot_sample", source_id=block.id, count_basis="allocation_at_page_entry",
        sample_size=draw.count, slot_pages=pages, runs=runs,
    )
    compiler.assignments.append(audit)
    return [(a + 1, b + 1) for a, b in windows]
