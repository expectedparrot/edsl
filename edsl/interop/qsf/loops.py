"""Compile literal Qualtrics Loop & Merge rows while retaining their export identities."""

from copy import deepcopy
from dataclasses import replace
from html import escape, unescape
from math import isfinite
import re

from ...surveys.qsf_parser import QSFParser
from .logic import boolean_expression
from .questions import make_name


_FIELD = re.compile(r"\$\{lm://Field/([1-9][0-9]*)\}")
_TEXT_KEYS = {
    "QuestionText",
    "QuestionText_Safe",
    "QuestionText_Unsafe",
    "QuestionDescription",
    "Display",
}


_CELL_ANSWER = re.compile(
    r"\$\{q://([^/{}]+)/(ChoiceGroup/SelectedChoices|ChoiceTextEntryValue)(?:/([^/{}]+))?\}"
)


def bind_display(logic, prior, row_id):
    """Point each current-row choice test at the expanded source question."""
    logic = deepcopy(logic)

    def bind(test):
        source = test.get("QuestionID")
        locator = test.get("ChoiceLocator", "")
        if (
            source not in prior
            or test.get("LogicType") != "Question"
            or test.get("Type") != "Expression"
            or test.get("QuestionIsInLoop") != "yes"
            or test.get("LoopAndMergeLoops") != "current"
            or test.get("LoopTarget", "none") != "none"
            or test.get("Operator") not in ("Selected", "NotSelected")
            or test.get("QuestionIDFromLocator", source) != source
            or test.get("LeftOperand", locator) != locator
            or not isinstance(locator, str)
            or not locator.startswith(f"q://{source}/SelectableChoice/")
            or locator.split("/")[-1] not in prior[source]
        ):
            return None
        virtual = f"{source}_loop_{row_id}"
        choice = locator.split("/")[-1]
        if locator != f"q://{source}/SelectableChoice/{choice}":
            return None
        target = f"q://{virtual}/SelectableChoice/{choice}"
        test.update(QuestionID=virtual, QuestionIDFromLocator=virtual,
                    ChoiceLocator=target, LeftOperand=target, QuestionIsInLoop="no")
        for key in ("Description", "LoopAndMergeLoops", "LoopTarget"):
            test.pop(key, None)
        return "True"

    if not boolean_expression(logic, bind):
        raise ValueError("Unsupported loop display condition")
    return logic


def bind_text(value, cells, key=None, *, prior_answers=()):
    if isinstance(value, dict):
        return {k: bind_text(v, cells, k, prior_answers=prior_answers) for k, v in value.items()}
    if isinstance(value, list):
        return [bind_text(v, cells, key, prior_answers=prior_answers) for v in value]
    if not isinstance(value, str) or "${lm://" not in value:
        return value
    if key not in _TEXT_KEYS or re.search(r"<[^>]*\$\{lm://", value):
        raise ValueError("Loop value occurs in a control or HTML attribute")

    def check_answer(pipe):
        if key == "Display" or pipe.groups() not in prior_answers:
            raise ValueError("Unresolved answer in loop field")
        return ""

    def insert(match):
        cell = cells.get(match[1])
        if (
            isinstance(cell, (int, float))
            and not isinstance(cell, bool)
            and isfinite(cell)
        ):
            cell = str(cell)
        if not isinstance(cell, str):
            raise ValueError("Missing loop field")
        # Keep the original references until the normal question compiler
        # binds them. Only text positions may depend on submitted answers.
        literal = _CELL_ANSWER.sub(check_answer, cell)
        if re.search(r"<[!a-zA-Z/]|\$\{|\{[{%#]", unescape(literal)):
            raise ValueError("Loop field contains markup or another expression")
        return escape(unescape(cell), quote=True)

    result = _FIELD.sub(insert, value)
    if "${lm://" in result:
        raise ValueError("Unrecognized loop expression")
    return result


def prepare_rows(compiler, block, prior_answers):
    options = block.raw.get("Options") or {}
    spec = options.get("LoopingOptions")
    if (
        options.get("Looping") != "Static"
        or not isinstance(spec, dict)
        or spec.keys() - {"Static", "Randomization", "TotalRandSubset"}
        or options.get("RandomizeQuestions") not in (None, False, "false", "None")
        or options.get("BlockRandomization")
        or compiler.block_placements[block.id] != 1
        or compiler.scripted
    ):
        return None
    policy = spec.get("Randomization", "None")
    table = spec.get("Static")
    if (
        not isinstance(table, dict)
        or not table
        or policy not in ("None", "All", "Subset")
    ):
        return None
    size = spec.get("TotalRandSubset")
    if policy == "Subset":
        if not re.fullmatch(r"[1-9][0-9]*", str(size)) or int(size) > len(table):
            return None
    elif size not in (None, ""):
        return None
    if any(
        not isinstance(k, str) or not re.fullmatch(r"[1-9][0-9]*", k) for k in table
    ):
        return None
    if any(not isinstance(row, dict) for row in table.values()):
        return None
    qids = [e.question_id for e in block.elements if e.kind == "question"]
    if (
        not qids
        or len(set(qids)) != len(qids)
        or any(
            e.kind not in ("question", "page_break") or e.raw.get("SkipLogic")
            for e in block.elements
        )
    ):
        return None
    if any(
        compiler.loop_references[qid].difference(qids) or compiler.question_placements[qid] != 1
        for qid in qids
    ):
        return None
    payloads = {}
    for qid in qids:
        raw = compiler.raw.get(qid, {})
        # Exports can retain translations for disabled languages. Only omit
        # them from the expanded copy when the source offers the base locale alone.
        overlays = raw.get("Language")
        available = compiler.source.options.raw.get("AvailableLanguages")
        language = compiler.source.language
        if (
            isinstance(overlays, dict)
            and isinstance(language, str)
            and language
            and isinstance(available, dict)
            and set(available) == {language}
            and all(isinstance(code, str) and code.casefold() != language.casefold()
                    for code in overlays)
        ):
            raw = {k: v for k, v in raw.items() if k != "Language"}
        if (
            raw.get("QuestionType")
            not in ("TE", "MC", "DB", "Timing", "Matrix", "Slider")
            or re.search(r"\$\{(?!lm://Field/)", str(raw))
            or not raw.get("DataExportTag")
            or not isinstance(raw["DataExportTag"], str)
            or any(
                raw.get(k)
                for k in (
                    "SkipLogic",
                    "ChoiceDisplayLogic",
                    "InPageDisplayLogic",
                    "QuestionJS",
                    "Language",
                )
            )
            or re.search(r"<(?:img|audio|video|iframe|script)\b", str(raw), re.I)
        ):
            return None
        payloads[qid] = raw
    if len({v["DataExportTag"] for v in payloads.values()}) != len(payloads):
        return None
    rows = {}
    try:
        for row_id in sorted(table, key=int):
            row = {}
            prior = {}
            for qid, raw in payloads.items():
                virtual = f"{qid}_loop_{row_id}"
                if virtual in compiler.questions:
                    return None
                tag = f"{row_id}_{raw['DataExportTag']}"
                if raw.get("DisplayLogic"):
                    raw = {**raw, "DisplayLogic": bind_display(raw["DisplayLogic"], prior, row_id)}
                payload = bind_text(raw, table[row_id], prior_answers=prior_answers)
                if (raw.get("QuestionType") == "MC" and not raw.get("DisplayLogic")
                        and not raw.get("Randomization") and isinstance(raw.get("Choices"), dict)):
                    prior[qid] = raw["Choices"]

                row[qid] = {
                    **payload,
                    "QuestionID": virtual,
                    "DataExportTag": "loop_" + tag,
                }
            rows[row_id] = row
    except ValueError:
        return None
    return policy, rows


def compile_loop(compiler, node, block, guard, uncertain, arm_guard):
    if uncertain:
        return False
    prepared = prepare_rows(compiler, block, compiler.prior_answer_pipes(node))
    if prepared is None:
        return False
    policy, rows = prepared
    parser = QSFParser({})
    options = {
        k: v
        for k, v in block.raw["Options"].items()
        if k not in ("Looping", "LoopingOptions")
    }
    plan = dict(
        kind="loop_rows", block_id=block.id, flow_id=node.id, policy=policy, rows={}
    )
    blocks = {}
    first = len(compiler.occurrences)
    for row_id, payloads in rows.items():
        elements = []
        for e in block.elements:
            if e.kind != "question":
                elements.append(e)
                continue
            raw = payloads[e.question_id]
            virtual = raw["QuestionID"]
            compiler.questions[virtual] = parser._normalize_question(virtual, raw)
            compiler.raw[virtual] = raw
            compiler.question_placements[virtual] = 1
            compiler.loop_aliases[virtual] = (
                e.question_id,
                row_id,
                f"{row_id}_{compiler.raw[e.question_id]['DataExportTag']}",
            )
            elements.append(
                replace(e, question_id=virtual, raw={**e.raw, "QuestionID": virtual})
            )
        row_block = replace(
            block, elements=elements, raw={**block.raw, "Options": options}
        )
        start = len(compiler.items)
        compiler.block(node, guard, uncertain, arm_guard, row_block=row_block)
        names = [item.question_name for item in compiler.items[start:]]
        row_name = make_name(f"qsf_loop_row_{row_id}", node.id, compiler.names)
        blocks[row_name] = names
        plan["rows"][row_id] = {"block": row_name, "questions": names}
    if policy in ("All", "Subset") and len(rows) > 1:
        name = make_name("qsf_loop_order", node.id, compiler.names)
        plan["order"] = name
        compiler.order_occurrences[name] = compiler.occurrences[first:]
        compiler.order_plans.append(
            dict(
                kind="block_order",
                flow_id=node.id,
                source_id=node.id,
                name=name,
                blocks=blocks,
                **(
                    {
                        "sample_size": int(
                            block.raw["Options"]["LoopingOptions"]["TotalRandSubset"]
                        )
                    }
                    if policy == "Subset"
                    else {}
                ),
            )
        )
    compiler.assignments.append(plan)
    return True
