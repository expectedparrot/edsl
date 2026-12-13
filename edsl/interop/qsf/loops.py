"""Compile static and answer-driven Loop & Merge rows with stable source IDs."""

import re
from copy import deepcopy
from dataclasses import replace
from html import escape, unescape
from math import isfinite

from ...scenarios import FileStore
from ...surveys.in_page_conditions import MatrixCellSelected
from ...surveys.qsf_parser import QSFParser
from .display_graphics import bind_graphic
from .logic import boolean_expression
from .questions import labels, make_name
from .randomization import uses_source_order
from .treatment import exclude_when

_FIELD = re.compile(r"\$\{lm://Field/([1-9][0-9]*)\}")
# Only a single passive library raster is supported. A source URL is an
# identifier for a supplied FileStore. Importing the survey never fetches it.
_IMAGE = re.compile(
    r'<img\s+src="https://[A-Za-z0-9.-]+\.qualtrics\.com/(?:CP|ControlPanel)/Graphic\.php'
    r'\?IM=(IM_[A-Za-z0-9]+)"(?:\s+(?:width|height)="[0-9]+")*'
    r'(?:\s+style="(?:\s*(?:width|height):\s*[0-9]+px;?\s*)+")?\s*/?>',
    re.I,
)
_IMAGE_FIELD = re.compile(r'(<img\s+src=")\$\{lm://Field/([1-9][0-9]*)\}(")', re.I)
_PASSIVE = re.compile(
    r'</?(?:b|strong|i|em|u|p|div)>|<br\s*/?>|<div style="text-align: (?:center|justify);">',
    re.I,
)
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
        test.update(
            QuestionID=virtual,
            QuestionIDFromLocator=virtual,
            ChoiceLocator=target,
            LeftOperand=target,
            QuestionIsInLoop="no",
        )
        for key in ("Description", "LoopAndMergeLoops", "LoopTarget"):
            test.pop(key, None)
        return "True"

    if not boolean_expression(logic, bind):
        raise ValueError("Unsupported loop display condition")
    return logic


def prompt_graphic(compiler, text):
    """Bind a previously validated row image to a reusable scenario field."""

    def bind(match):
        key = (match[1], "")
        image = compiler.graphics.get(key, compiler.graphics.get(match[1]))
        compiler.scenario_field_names.update(compiler.names)
        field = bind_graphic(
            key, image, compiler.graphic_fields, compiler.scenario_field_names
        )
        compiler.names.add(field)
        return "\n\n![]({{ scenario." + field + " }})\n\n"

    return _IMAGE.sub(bind, text)


def has_graphic(graphics, text):
    match = _IMAGE.search(text)
    if not match or len(re.findall(r"<img\b", text, re.I)) != 1:
        return False
    image = graphics.get((match[1], ""), graphics.get(match[1]))
    return (
        isinstance(image, FileStore)
        and image.base64_string
        and image.mime_type in ("image/png", "image/jpeg", "image/gif", "image/webp")
    )


def bind_text(value, cells, key=None, *, prior_answers=()):
    if isinstance(value, dict):
        return {
            k: bind_text(v, cells, k, prior_answers=prior_answers)
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [bind_text(v, cells, key, prior_answers=prior_answers) for v in value]
    if not isinstance(value, str):
        return value
    if "${q://" in value:
        if (
            key not in _TEXT_KEYS - {"Display"}
            or re.search(r"<[^>]*\$\{q://", value)
            or "${q://" in _CELL_ANSWER.sub("", value)
            or any(
                m.groups() not in prior_answers for m in _CELL_ANSWER.finditer(value)
            )
        ):
            raise ValueError("Unsupported prior answer in loop prompt")
    if key in _TEXT_KEYS - {"Display"} and "<img" in value.lower():

        def source(match):
            url = cells.get(match[2])
            if (
                not isinstance(url, str)
                or '"' in url
                or not _IMAGE.fullmatch('<img src="' + url + '">')
            ):
                raise ValueError("Loop image requires a Qualtrics library reference")
            return match[1] + url + match[3]

        value = _IMAGE_FIELD.sub(source, value)
    if "${lm://" not in value:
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
        if key != "Display" and _IMAGE.fullmatch(cell.strip()):
            return cell
        plain = _PASSIVE.sub("", literal)
        if re.search(r"<[!a-zA-Z/]|\$\{|\{[{%#]", unescape(plain)):
            raise ValueError(
                "Loop field contains unsupported markup or another expression"
            )
        # Only retain simple formatting already handled by the native prompt
        # converter. Escape every text fragment, including encoded delimiters.
        parts = []
        start = 0
        for tag in _PASSIVE.finditer(cell):
            parts.extend((escape(unescape(cell[start : tag.start()])), tag[0]))
            start = tag.end()
        parts.append(escape(unescape(cell[start:])))
        return "".join(parts)

    result = _FIELD.sub(insert, value)
    if key != "Display":
        # Resolve the ordinal after the compiler has assigned native block
        # names and checked the source prompt for authored Jinja expressions.
        remaining = result.replace("${lm://CurrentLoopNumber}", "").replace(
            "${lm://TotalLoops}", ""
        )
    else:
        remaining = result
    if "${lm://" in remaining:
        raise ValueError("Unrecognized loop expression")
    return result


def answer_rows(compiler, spec, table):
    """Bind Field/1 and eligibility to the same stable source choice ID."""
    qid = spec.get("QID")
    locator = spec.get("Locator")
    if (
        not isinstance(qid, str)
        or not isinstance(locator, str)
        or locator != spec.get("ChoiceGroupLocator")
        or qid not in compiler.earlier_answers
        or compiler.question_placements[qid] != 1
        or spec.get("Randomization", "None") not in ("None", "All")
        or any("1" in row for row in table.values())
    ):
        return None
    question, items = compiler.earlier_answers[qid]
    source = compiler.raw[qid]
    if len(items) != 1 or any(
        source.get(k)
        for k in (
            "Randomization",
            "ChoiceRandomization",
            "ChoiceDisplayLogic",
            "DynamicChoices",
            "DynamicAnswers",
            "DynamicChoicesData",
            "DynamicAnswersData",
            "QuestionJS",
        )
    ):
        return None
    item = items[0]
    choices = dict(zip((c.id for c in question.choices), labels(question.choices)))
    if (
        set(choices) != set(table)
        or len(choices) != len(question.choices)
        or any(re.search(r"\$\{|\{[{%#]", value) for value in choices.values())
    ):
        return None
    prefix = f"q://{qid}/ChoiceGroup/"
    conditions = {}
    if locator in (prefix + "SelectedChoices", prefix + "UnselectedChoices"):
        if (
            item.question_type not in ("checkbox", "multiple_choice")
            or list(choices.values()) != item.question_options
        ):
            return None
        operator = (
            "Selected" if locator == prefix + "SelectedChoices" else "NotSelected"
        )
        for key in choices:
            test = dict(
                ChoiceLocator=f"q://{qid}/SelectableChoice/{key}", Operator=operator
            )
            conditions[key] = compiler.answer_test(
                test, (question, items), allow_missing=True
            )
    elif locator.startswith(prefix + "SelectedChoicesForAnswer/"):
        answer = locator[len(prefix + "SelectedChoicesForAnswer/") :]
        options = dict(zip((c.id for c in question.scale), labels(question.scale)))
        if (
            item.question_type not in ("matrix", "checkbox_matrix")
            or source.get("Selector") != "Likert"
            or list(choices.values()) != item.question_items
            or list(options.values()) != item.question_options
            or answer not in options
        ):
            return None
        for key, label in choices.items():
            conditions[key] = MatrixCellSelected(
                source=item.question_name, row=label, option=options[answer]
            ).expression(multiple=item.question_type == "checkbox_matrix")
    else:
        return None
    if not all(conditions.values()):
        return None
    return {k: {**table[k], "1": label} for k, label in choices.items()}, conditions


def prepare_rows(compiler, block, prior_answers):
    options = block.raw.get("Options") or {}
    spec = options.get("LoopingOptions")
    if (
        options.get("Looping") not in ("Static", "Question")
        or not isinstance(spec, dict)
        or not uses_source_order(block)
        or options.get("BlockRandomization")
        or compiler.block_placements[block.id] != 1
        or compiler.scripted
    ):
        return None
    driven = options["Looping"] == "Question"
    allowed = {"Static", "Randomization", "TotalRandSubset"}
    if driven:
        allowed.update({"Locator", "QID", "ChoiceGroupLocator"})
    if spec.keys() - allowed:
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
    conditions = {}
    if driven:
        bound = answer_rows(compiler, spec, table)
        if not bound:
            return None
        table, conditions = bound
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
        compiler.loop_references[qid].difference(qids)
        or compiler.question_placements[qid] != 1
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
            and all(
                isinstance(code, str) and code.casefold() != language.casefold()
                for code in overlays
            )
        ):
            raw = {k: v for k, v in raw.items() if k != "Language"}
        if (
            raw.get("QuestionType")
            not in ("TE", "MC", "DB", "Timing", "Matrix", "Slider")
            or re.search(
                r"\$\{(?!q://|lm://(?:Field/|CurrentLoopNumber\}|TotalLoops\}))",
                str(raw),
            )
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
            or re.search(r"<(?:audio|video|iframe|script)\b", str(raw), re.I)
            or any(
                re.search(r"<img\b", str(v), re.I)
                for k, v in raw.items()
                if k not in _TEXT_KEYS - {"Display"}
            )
        ):
            return None
        # The number of eligible rows is response dependent. A static
        # ordinal or the unfiltered draw would misstate it.
        if driven and re.search(
            r"\$\{lm://(?:CurrentLoopNumber|TotalLoops)\}", str(raw)
        ):
            return None
        payloads[qid] = raw
    # Export tags need not be unique. The original QID and row key
    # identify the source response, and make_name disambiguates native names.
    rows = {}
    try:
        for row_id in list(table) if driven else sorted(table, key=int):
            row = {}
            prior = {}
            for qid, raw in payloads.items():
                virtual = f"{qid}_loop_{row_id}"
                if virtual in compiler.questions:
                    return None
                tag = f"{row_id}_{raw['DataExportTag']}"
                if raw.get("DisplayLogic"):
                    raw = {
                        **raw,
                        "DisplayLogic": bind_display(
                            raw["DisplayLogic"], prior, row_id
                        ),
                    }
                payload = bind_text(raw, table[row_id], prior_answers=prior_answers)
                prompt = payload.get("QuestionText") or ""
                if re.search(r"<img\b", prompt, re.I) and (
                    raw.get("QuestionType")
                    not in ("MC", "Matrix", "DB", "TE", "Slider")
                    or not has_graphic(compiler.graphics, prompt)
                ):
                    return None
                if (
                    raw.get("QuestionType") == "MC"
                    and not raw.get("DisplayLogic")
                    and not raw.get("Randomization")
                    and isinstance(raw.get("Choices"), dict)
                ):
                    prior[qid] = raw["Choices"]

                row[qid] = {
                    **payload,
                    "QuestionID": virtual,
                    "DataExportTag": "loop_" + tag,
                }
            rows[row_id] = row
    except ValueError:
        return None
    return policy, rows, conditions


def compile_loop(compiler, node, block, guard, uncertain, arm_guard):
    if uncertain:
        return False
    prepared = prepare_rows(compiler, block, compiler.prior_answer_pipes(node))
    if prepared is None:
        return False
    policy, rows, conditions = prepared
    parser = QSFParser({})
    options = {
        k: v
        for k, v in block.raw["Options"].items()
        if k not in ("Looping", "LoopingOptions", "RandomizeQuestions", "Randomization")
    }
    plan = dict(
        kind="loop_rows", block_id=block.id, flow_id=node.id, policy=policy, rows={}
    )
    if conditions:
        plan["eligibility"] = conditions
    blocks = {}
    first = len(compiler.occurrences)
    shuffled = policy in ("All", "Subset") and len(rows) > 1
    order = make_name("qsf_loop_order", node.id, compiler.names) if shuffled else None
    count = (
        int(block.raw["Options"]["LoopingOptions"]["TotalRandSubset"])
        if policy == "Subset"
        else len(rows)
    )
    for index, (row_id, payloads) in enumerate(rows.items(), 1):
        row_name = make_name(f"qsf_loop_row_{row_id}", node.id, compiler.names)
        ordinal = (
            "{{ run.block_positions[" + repr(order) + "][" + repr(row_name) + "] }}"
            if order
            else str(index)
        )
        elements = []
        for e in block.elements:
            if e.kind != "question":
                elements.append(e)
                continue
            raw = payloads[e.question_id]
            virtual = raw["QuestionID"]
            compiler.loop_positions[virtual] = (ordinal, str(count))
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
        skip = (
            exclude_when(guard, f"not ({conditions[row_id]})") if conditions else guard
        )
        compiler.block(node, skip, uncertain, arm_guard, row_block=row_block)
        names = [item.question_name for item in compiler.items[start:]]
        blocks[row_name] = names
        plan["rows"][row_id] = {"block": row_name, "questions": names}
    if order:
        plan["order"] = order
        compiler.order_occurrences[order] = compiler.occurrences[first:]
        compiler.order_plans.append(
            dict(
                kind="block_order",
                flow_id=node.id,
                source_id=node.id,
                name=order,
                blocks=blocks,
                **({"sample_size": count} if policy == "Subset" else {}),
            )
        )
    compiler.assignments.append(plan)
    return True
