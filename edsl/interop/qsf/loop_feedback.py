"""Read submitted entries and the realized prompt from an earlier full table."""

import re
from html import unescape

from ...questions import QuestionCompute
from .piping import pipe_text, text_answer_expression
from .questions import display, make_name
from .static_messages import styled_passage


_ENTRY = r"([1-9][0-9]*)_(QID[0-9]+)"
_REFERENCE = re.compile(r"q://" + _ENTRY + r"/ChoiceTextEntryValue")
_OFFSET = re.compile(
    r"\$e\{\s*(-?[0-9]{1,12}(?:\.[0-9]{1,8})?)\s*([+-])\s*q://" + _ENTRY + r"/ChoiceTextEntryValue\s*\}"
)
_PROMPT = re.compile(r"\$\{q://" + _ENTRY + r"/QuestionText\}")


def remember_visit(compiler, block, row_id, payloads, answers):
    for source, payload in payloads.items():
        virtual = payload["QuestionID"]
        if not (
            row_id.isdecimal()
            and compiler.question_placements[source] == 1
            and source in compiler.raw
            and virtual in answers
            and len(answers[virtual][1]) == 1
            and not payload.get("DisplayLogic")
            and not payload.get("InPageDisplayLogic")
            and f"{row_id}_{source}" not in compiler.raw
        ):
            continue
        (item,) = answers[virtual][1]
        if (
            item.question_type == "free_text"
            and payload.get("Selector") == "SL"
            and answers[virtual][0].validation
            and answers[virtual][0].validation.force_response
        ):
            compiler.visit_entries[row_id, source] = (block.id, item.question_name)
        if item.question_type == "survey_message" and virtual in compiler.loop_draws:
            text = item.question_text
            if (
                not re.search(r"\$\{|\$e\{|{%|{#|scenario\.", text)
                and display(compiler.loop_draws[virtual]) == text
            ):
                compiler.visit_prompts[row_id, source] = text


def save_visit_prompts(compiler, node):
    """Reuse the previous draw rather than evaluating a second random integer."""
    if (
        node.type != "embedded_data"
        or not compiler.visit_prompts
        or node.children
        or node.raw.keys() - {"Type", "FlowID", "EmbeddedData"}
    ):
        return False
    items = node.raw.get("EmbeddedData")
    if not isinstance(items, list) or not items:
        return False
    sources = {}
    for row in items:
        if not isinstance(row, dict) or not isinstance(row.get("Value"), str):
            return False
        ref = _PROMPT.fullmatch(row["Value"])
        key = row.get("Field")
        if (
            not ref
            or ref.groups() not in compiler.visit_prompts
            or not isinstance(key, str)
            or not key.isidentifier()
            or key in sources
            or compiler.writer_spellings[key.casefold()] != 1
            or row.get("Type") != "Custom"
            or row.get("VariableType") not in (None, "Nominal")
            or row.keys() - {"Type", "Field", "Value", "Description", "VariableType"}
        ):
            return False
        sources[key] = ref.groups()
    start = len(compiler.items)
    fields = {}
    for key, ref in sources.items():
        name = make_name(f"qsf_{key}", node.id, compiler.names)
        compiler.items.append(
            QuestionCompute(
                question_name=name,
                question_text=compiler.visit_prompts[ref],
                result_type="text",
            )
        )
        fields[key] = name
    compiler.field_windows.append((start, len(compiler.items) - 1))
    compiler.assignments.append(
        dict(
            kind="loop_prompt_fields",
            flow_id=node.id,
            fields=fields,
            sources={k: list(v) for k, v in sources.items()},
        )
    )
    return True


def _plain(text):
    return " ".join(display(text).split())


def _interval_copy(compiler, qid, raw, group, table, row):
    """Recover a single broken upper operand only with an exact earlier copy.

    Require a common numbered template across the entire set of shuffled
    siblings. A different existing source or just one similar page cannot
    disambiguate a malformed operand.
    """
    text = raw["QuestionText"]
    draft = raw.get("QuestionText_Unsafe")
    terms = list(_OFFSET.finditer(text))
    if (
        len(terms) != 2
        or not isinstance(draft, str)
        or len(group) < 3
        or qid not in group
        or len(group) != len(set(group))
    ):
        return None
    low, high = terms
    if (
        low[1] != high[1]
        or low[2] != "-"
        or high[2] != "+"
        or low[3] != row
        or high[3] != row
        or high[4] in compiler.raw
        or high[4] != "QID" + row
        or (row, low[4]) not in compiler.visit_entries
    ):
        return None
    repaired = text[: high.start(4)] + low[4] + text[high.end(4) :]
    copies = []
    seen = set()

    def normalized(body, key, number):
        url = table[key].get("1")
        if not isinstance(url, str) or not url or body.count(url) != 1:
            return None
        body = _plain(body.replace(url, "Image"))
        body = body.replace("q://" + key + "_", "q://row_")
        body = re.sub(r"(?<!\w)" + re.escape(number) + r"(?!\w)", "Value", body)
        return re.sub(r"\s*([+-])\s*", r"\1", body)

    pattern = normalized(repaired, row, low[1])
    if not pattern or len(group) != len(table):
        return None
    for other in group:
        body = repaired if qid == other else compiler.raw[other].get("QuestionText")
        if not isinstance(body, str):
            return None
        pair = list(_OFFSET.finditer(body))
        if len(pair) != 2:
            return None
        key = pair[0][3]
        if (
            key in seen
            or key not in table
            or normalized(body, key, pair[0][1]) != pattern
            or pair[0][1] != pair[1][1]
            or pair[0][4] != pair[1][4]
            or any(
                k != key or (k, source) not in compiler.visit_entries
                for k, source in _REFERENCE.findall(body)
            )
        ):
            return None
        seen.add(key)
        if qid != other and _plain(body) == _plain(draft):
            copies.append(other)
    if len(copies) != 1:
        return None
    return repaired, dict(witness_id=copies[0], referenced_id=high[4], local_id=low[4])


def _siblings(compiler, destination):
    for parent in compiler.execution_flow.children:
        if parent.type != "randomizer" or not any(c.id == destination for c in parent.children):
            continue
        group = []
        for child in parent.children:
            block = compiler.blocks.get(child.block_id)
            if not block or child.type not in ("block", "standard"):
                return []
            messages = [
                e.question_id
                for e in block.elements
                if compiler.raw.get(e.question_id, {}).get("QuestionType") == "DB"
            ]
            if len(messages) != 1 or compiler.question_placements[messages[0]] != 1:
                return []
            group.extend(messages)
        return group
    return []


def numbered_feedback(compiler, node, q, raw):
    """Bind by table ID regardless of either the source or feedback permutation."""
    text = raw.get("QuestionText")
    if (
        not compiler.visit_entries
        or not isinstance(text, str)
        or not _REFERENCE.search(text)
        or q.raw_text != text
        or q.type != "descriptive"
        or q.choices
        or q.scale
        or raw.get("QuestionType") != "DB"
        or raw.get("Selector") != "TB"
        or compiler.scripted
        or raw.get("QuestionJS")
        or raw.get("QuestionText_Safe", text) != text
        or re.search(r"<[^>]*\$|{{|{%|{#|QsfVisitToken", unescape(text))
    ):
        return None
    refs = _REFERENCE.findall(text)
    row = refs[0][0]
    first = compiler.visit_entries.get(refs[0])
    if not first or first[0] not in compiler.preceding_blocks.get((node.block_id, node.id), ()):
        return None
    block = first[0]
    proof = None
    if any(ref not in compiler.visit_entries for ref in refs):
        table = compiler.blocks[block].raw["Options"]["LoopingOptions"]["Static"]
        recovery = _interval_copy(compiler, q.id, raw, _siblings(compiler, node.id), table, row)
        if not recovery:
            return None
        text, proof = recovery
        refs = _REFERENCE.findall(text)
    if any(
        key != row or compiler.visit_entries.get((key, source), (None,))[0] != block
        for key, source in refs
    ):
        return None
    answers = {
        (key + "_" + source, "ChoiceTextEntryValue", None): compiler.visit_entries[key, source][1]
        for key, source in refs
    }
    slots = {}

    def mask(match):
        token = f"QsfVisitToken{len(slots)}End"
        op = _OFFSET.fullmatch(match[0])
        if op:
            name = answers[op[3] + "_" + op[4], "ChoiceTextEntryValue", None]
            factor = 1 if op[2] == "-" else -1
            slots[token] = (
                "{{ " + text_answer_expression(name) + f" | answer_scale({factor}, {op[1]!r})" + " }}"
            )
        else:
            slots[token] = pipe_text(match[0], answers, prompt=True)
        return token

    masked = re.sub(_OFFSET.pattern + r"|\$\{" + _REFERENCE.pattern + r"\}", mask, text)
    if not slots or re.search(r"\$\{|\$e\{|q://", masked):
        return None
    from .loops import prompt_images, prompt_graphic, has_graphic

    images = prompt_images(masked)
    if images:
        if len(images) != 1 or not has_graphic(compiler.graphics, masked):
            return None
        masked = masked.replace(images[0][0], "QsfVisitTokenImage")
    lines = styled_passage(masked)
    if not lines or any(
        line.style or line.list_id or line.underline or line.element != "p" for line in lines
    ):
        return None
    body = "\n\n".join(line.text for line in lines)
    if not body or any(body.count(k) != 1 for k in slots):
        return None
    for key, value in slots.items():
        body = body.replace(key, value)
    if images:
        if body.count("QsfVisitTokenImage") != 1:
            return None
        body = body.replace("QsfVisitTokenImage", prompt_graphic(compiler, images[0][0])).strip()
    plan = dict(
        kind="loop_feedback",
        source_id=q.id,
        flow_id=node.id,
        block_id=block,
        row_id=row,
        entries={source: compiler.visit_entries[key, source][1] for key, source in refs},
    )
    if proof:
        plan["recovered_operand"] = proof
        compiler.report(
            q.id,
            "EntryReference",
            f"Inferred {proof['local_id']} for missing {proof['referenced_id']} from "
            f"copied interval {proof['witness_id']} and matching row templates. Verify before launch.",
            category="question_content",
        )
    compiler.assignments.append(plan)
    return body
