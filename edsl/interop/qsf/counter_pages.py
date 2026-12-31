"""Specialize an authored chain of repeated pages controlled by a local counter."""

from dataclasses import replace
from html import escape
import re

from ...questions import QuestionCompute, QuestionMatrix, SurveyMessage
from ...surveys.in_page_conditions import literal
from ...surveys.rules import matrix_column_condition
from .logic import boolean_expression
from .prompt_content import styled_prompt
from .questions import display, labels, make_name
from .randomization import uses_source_order
from .skips import automatic_page_size
from .treatment import initial_literals


_UNKNOWN = object()
_INCREMENT = re.compile(r"\$e\{1\+e://Field/(\w+)\}")
_PIPE = re.compile(r"\$\{e://Field/(\w+)\}")


def _require(ok):
    if not ok:
        raise ValueError("unproven repeated page")


def _visible(raw, fields):
    """An unknown field can occur in an alternative disabled by the local arm."""
    if "DisplayLogic" not in raw:
        return True

    def compare(test):
        _require(
            test.get("LogicType") == "EmbeddedField" and test.get("Type") == "Expression"
            and not test.keys() - {"LogicType", "Type", "LeftOperand", "Operator", "RightOperand",
                                   "Description", "Conjuction", "Conjunction"}
        )
        key, op, target = test["LeftOperand"], test["Operator"], test["RightOperand"]
        _require(isinstance(target, str) and op in ("EqualTo", "GreaterThanOrEqual"))
        if key not in fields:
            return _UNKNOWN
        if op == "EqualTo":
            return fields[key] == target
        _require(all(re.fullmatch(r"[0-9]{1,9}", x) for x in (fields[key], target)))
        return int(fields[key]) >= int(target)

    def combine(op, values):
        decisive = op == "or"
        if any(x is decisive for x in values):
            return decisive
        return _UNKNOWN if _UNKNOWN in values else not decisive

    value = boolean_expression(raw["DisplayLogic"], compare, combine)
    _require(isinstance(value, bool))
    return value


def _text(value, fields):
    text = _PIPE.sub(lambda m: escape(fields[m[1]]), value)
    _require(not re.search(r"\$e?\{|\{[{%#]|<(?:img|audio|video|iframe|script|style|object|a)\b", text, re.I))
    return text


def _write(step):
    """Separate literal assignments from closed self-increments."""
    _require(step.type == "embedded_data" and not step.children)
    _require(step.raw.keys() <= {"Type", "FlowID", "Description", "EmbeddedData"})
    entries = step.raw["EmbeddedData"]
    increments, checked = set(), []
    for entry in entries:
        match = _INCREMENT.fullmatch(entry.get("Value") or "")
        if match:
            _require(match[1] == entry["Field"])
            increments.add(match[1])
        checked.append(dict(entry, Value="0") if match else entry)
    values = initial_literals(replace(step, raw={**step.raw, "EmbeddedData": checked}))
    _require(values and len(values) == len(entries))
    return {k: v for k, v in values.items() if k not in increments}, increments


def _flat(children):
    """Flatten ordered group wrappers without flattening the branch decisions."""
    for step in children:
        if step.type == "group":
            _require(not step.raw.keys() - {"Type", "FlowID", "Description", "Flow"})
            yield from _flat(step.children)
        else:
            yield step


def _chain(group):
    """Each continuation increments the same field and revisits the same block.

    A sibling can restart a nested sequence only with the identical stop test.
    If a prior segment stopped, that answer is still the latest submission.
    """
    _require(group.raw.keys() <= {"Type", "FlowID", "Description", "Flow"})
    start, body, *tail = group.children
    _require(body.type == "group")
    first, *pending = _flat([body])
    _require(first.type in ("block", "standard") and pending)
    while tail and tail[0].type == "branch":
        pending.append(tail.pop(0))
    steps = [(first, None, None)]
    key = gate = None
    while pending:
        branch = pending.pop(0)
        _require(branch.type == "branch" and not branch.raw.keys() - {
            "Type", "FlowID", "Description", "BranchLogic", "Flow",
        })
        test = boolean_expression(branch.branch_logic, lambda t: t, combine=lambda *_: None)
        _require(isinstance(test, dict) and test.get("LogicType") == "Question"
                 and test.get("Type") == "Expression" and test.get("Operator") == "EqualTo"
                 and test.get("RightOperand") == "0" and test.get("QuestionIsInLoop") in (None, "no"))
        qid, locator = test["QuestionID"], test["ChoiceLocator"]
        _require(test.keys() <= {
            "LogicType", "QuestionID", "QuestionIsInLoop", "ChoiceLocator", "Operator",
            "QuestionIDFromLocator", "LeftOperand", "RightOperand", "Type", "Description",
        })
        link = re.fullmatch(r"q://([^/]+)/SelectedAnswerCount/([0-9]+)", locator)
        _require(link and link[1] == qid == test.get("QuestionIDFromLocator", qid)
                 and test.get("LeftOperand", locator) == locator and gate in (None, (qid, link[2])))
        gate = qid, link[2]
        write, visit, *nested = _flat(branch.children)
        values, increments = _write(write)
        _require(not values and len(increments) == 1 and key in (None, *increments))
        key, = increments
        _require(visit.type in ("block", "standard") and visit.block_id == first.block_id)
        steps.append((visit, branch, write))
        pending[:0] = nested
    values, _ = _write(start)
    _require(key and re.fullmatch(r"0|[1-9][0-9]{0,8}", values[key]))
    return steps, key, values, gate, tail


def _constants(compiler, group):
    fields = {}
    for child in compiler.execution_flow.children:
        if _contains(child, group):
            return fields
        if child.type == "embedded_data":
            for key, value in (initial_literals(child) or {}).items():
                if compiler.writer_spellings[key.casefold()] == 1:
                    fields[key] = value
    return {}


def _contains(node, target):
    return node is target or any(_contains(c, target) for c in node.children)


def _balance_row(text):
    """Close emphasis before its enclosing span and discard surplus closing spans."""
    tags = []

    def balance(match):
        closing, name = match.groups()
        if not closing:
            tags.append(name)
        elif name == "span" and not tags:
            return ""
        elif name == "span" and tags[-2:] == ["span", "strong"]:
            del tags[-2:]
            return "</strong></span>"
        else:
            _require(tags and tags.pop() == name)
        return match[0]

    result = re.sub(r"<(/?)(span|strong)\b[^>]*>", balance, text)
    _require(not tags)
    return result


def _page(compiler, block, fields, gate, names):
    """Build only the visible rows, keyed by their authored IDs rather than labels."""
    _require(len({e.question_id for e in block.elements}) == len(block.elements))
    page = []
    for element in block.elements:
        qid = element.question_id
        _require(element.kind == "question" and qid and element.raw.keys() <= {"Type", "QuestionID"} and qid not in compiler.duplicate_qids)
        q, raw = compiler.questions[qid], compiler.raw[qid]
        _require(not any(raw.get(key) for key in (
            "QuestionJS", "InPageDisplayLogic", "Randomization", "AnswerRandomization",
            "DynamicChoices", "DynamicAnswers", "DefaultChoices", "GradingData", "SkipLogic",
        )))
        if not _visible(raw, fields):
            continue
        text = _text(q.raw_text, fields)
        name = make_name(q.export_tag, qid, names)
        ids, rows = [], []
        if raw["QuestionType"] == "Matrix":
            _require(raw.get("Selector") == "Likert" and raw.get("SubSelector") == "SingleAnswer")
            _require([c.id for c in q.choices] == list(map(str, raw["ChoiceOrder"]))
                     and set(raw["Choices"]) == {c.id for c in q.choices}
                     and len(q.choices) == len(raw["Choices"]))
            for choice in q.choices:
                row = raw["Choices"][choice.id]
                _require(row.keys() <= {"Display", "DisplayLogic", "InputWidth", "InputHeight"})
                if _visible(row, fields):
                    ids.append(choice.id)
                    rows.append(_text(row["Display"], fields))
        else:
            _require(raw["QuestionType"] == "DB" and raw.get("Selector") == "TB" and not q.choices)
        if qid == gate[0]:
            settings = raw["Validation"]["Settings"]
            _require(len(ids) == 1 and q.validation.force_response is True
                     and settings.get("Type") in (None, "None")
                     and settings.keys() <= {"ForceResponse", "ForceResponseType", "Type"})
            options = labels(q.scale)
            _require([c.id for c in q.scale] == list(map(str, raw["AnswerOrder"]))
                     and len(options) >= 2 and gate[1] in raw["Answers"]
                     and len(set(options)) == len(options) == len(raw["Answers"])
                     and set(raw["Answers"]) == {c.id for c in q.scale}
                     and all(c.text and not raw["Answers"][c.id].keys() - {"Display"}
                             and _text(c.text, fields) == c.text for c in q.scale))
            key = "row_" + ids[0]
            item = QuestionMatrix(question_name=name, question_text=display(text),
                                  question_items=[key], item_labels={key: display(rows[0])},
                                  question_options=options)
            rich = None
        else:
            _require(not q.scale and not raw.get("Answers") and not raw.get("AnswerOrder")
                     and not (q.validation and q.validation.force_response))
            body = "<br>".join([text, *map(_balance_row, rows)])
            item = SurveyMessage(question_name=name, question_text=display(body))
            rich = styled_prompt(body, name)
        page.append((q, item, ids, rich))
    _require(page and (gate[0] is None or page[-1][0].id == gate[0]))
    return page


def _recap(compiler, tail, fields, field, first, pages, names):
    """An immediately following page can repeat the final list before asking a question."""
    if not tail or tail[0].type != "group" or not tail[0].children:
        return None
    visit = tail[0].children[0]
    if (visit.type not in ("standard", "block") or visit.raw.keys() - {"Type", "ID", "FlowID"}
            or tail[0].raw.keys() - {"Type", "Description", "Flow", "FlowID"}):
        return None
    block = compiler.blocks.get(visit.block_id)
    if not block or not uses_source_order(block) or (block.raw.get("Options") or {}).get("Looping"):
        return None
    controls, lists = [], []
    static = {k: v for k, v in fields.items() if k != field}
    for element in block.elements:
        raw = compiler.raw.get(element.question_id, {})
        if (element.kind != "question" or element.raw.keys() - {"Type", "QuestionID"}
                or element.question_id in compiler.duplicate_qids
                or raw.get("InPageDisplayLogic") or raw.get("QuestionJS") or raw.get("SkipLogic")):
            return None
        visible = _visible(raw, static)
        if raw.get("QuestionType") == "Matrix" and not raw.get("Answers"):
            if controls:
                return None
            if visible:
                lists.append(element)
        elif raw.get("QuestionType") in ("MC", "Slider"):
            if visible:
                controls.append(element)
        else:
            return None
    if len(lists) != 1 or not controls:
        return None
    # Only repeat a list whose entire row bank and row gates agree at every visit.
    target = compiler.raw[lists[0].question_id]
    for page in pages:
        if not any(
            not q.scale and compiler.raw[q.id].get("Choices") == target.get("Choices")
            and compiler.raw[q.id].get("ChoiceOrder") == target.get("ChoiceOrder")
            for q, *_ in page
        ):
            return None
    header = replace(block, elements=lists)
    variants = [_page(compiler, header, {**fields, field: str(first + i)}, (None, None), names)[0]
                for i in range(len(pages))]
    return visit, replace(block, elements=controls), variants


def _install_recap(compiler, recap, audit, guard, uncertain, arm_guard):
    visit, block, variants = recap
    start = len(compiler.items)
    audit["recap"] = dict(flow_id=visit.id, qid=variants[0][0].id, messages=[])
    compiler.referenced[variants[0][0].id] += 1
    for step, (q, item, ids, rich) in zip(audit["visits"], variants, strict=True):
        name = item.question_name
        audit["recap"]["messages"].append(name)
        compiler.items.append(item)
        compiler.message_prompts[name], css = rich
        if css:
            compiler.message_css[name] = css
        skip = "{{ " + audit["result"] + ".answer }} != " + str(step["value"])
        compiler.rules.append((name, f"({guard}) or ({skip})" if guard else skip))
        compiler.crosswalk.append(dict(
            flow_id=visit.id, block_id=block.id, qid=q.id, export_tag=q.export_tag,
            edsl_names=[name], counter_value=step["value"], visible_row_ids=ids,
        ))
    # The ordinary block compiler owns the remaining controls, validation
    # and presentation. Only the proven local gates have been resolved.
    previous = compiler.raw
    compiler.raw = previous.copy()
    for element in block.elements:
        qid = element.question_id
        compiler.raw[qid] = {k: v for k, v in previous[qid].items() if k != "DisplayLogic"}
    position = len(compiler.pages)
    try:
        compiler.block(visit, guard, uncertain, arm_guard, row_block=block)
    finally:
        compiler.raw = previous
    if len(compiler.pages) > position:
        group, _, end = compiler.pages[position]
        compiler.pages[position] = group, start, end
    else:
        compiler.pages.append((block, start, len(compiler.items)))


def compile_counter_pages(compiler, group, guard, uncertain, arm_guard, *, trial=False, check=False):
    """Commit a complete, verified chain or defer the whole thing to normal traversal."""
    if (compiler.scripted or len(group.children) < 2 or group.children[0].type != "embedded_data"
            or group.children[1].type != "group" or automatic_page_size(compiler.source.options.raw) != 0):
        return False
    try:
        steps, field, initial, gate, tail = _chain(group)
        block = compiler.blocks[steps[0][0].block_id]
        _require(uses_source_order(block) and not (block.raw.get("Options") or {}).get("Looping"))
        _require(all(not visit.raw.keys() - {"Type", "ID", "FlowID"} for visit, _, _ in steps))
        fields = {**_constants(compiler, group), **initial}
        first = int(initial[field])
        names = compiler.names.copy()
        pages = [_page(compiler, block, {**fields, field: str(first + i)}, gate, names)
                 for i in range(len(steps))]
        question = compiler.questions[gate[0]]
        stop = dict(zip((c.id for c in question.scale), labels(question.scale)))[gate[1]]
        result = make_name("qsf_" + field, group.id, names)
        last = first + len(steps) - 1
        values = [str(last)]
        for page, number in zip(pages[:-1], range(first, last), strict=True):
            item = page[-1][1]
            ref = item.question_name
            row = literal(item.question_items[0])
            values.append(
                f"{number} if {ref} is defined and {ref}.answer is mapping "
                f"and {ref}.answer[{row}] == {literal(stop)} else {last}"
            )
        counter = QuestionCompute(question_name=result, question_text="{{ [" + ", ".join(values) + "] | min }}")
        recap = _recap(compiler, tail, fields, field, first, pages, names)
        if trial:
            _require(recap and len(tail) == 1)
        if check:
            return {"field": field, "controls": [e.question_id for e in recap[1].elements]}
    except (ValueError, TypeError, KeyError, AttributeError):
        return False

    compiler.names.update(names)
    # Bind the final value only when the chain owns every write. Preserve
    # diagnostics for other writes sharing the initializer or an uncertain order.
    owned = (not guard and not uncertain and compiler.literal_writes
             and compiler.writer_spellings[field.casefold()] == len(steps))
    if not trial and (not owned or len(group.children[0].raw["EmbeddedData"]) != 1):
        compiler.visit(group.children[0], guard, uncertain)
    audit = dict(kind="counter_pages", flow_id=group.id, block_id=block.id, field=field,
                 result=result, matrix_qid=gate[0], stop_column=gate[1], visits=[])
    compiler.assignments.append(audit)
    audit["initial_flow_id"] = group.children[0].id
    for i, ((visit, branch, write), page) in enumerate(zip(steps, pages, strict=True)):
        start = len(compiler.items)
        rows = {}
        for element in block.elements:
            compiler.referenced[element.question_id] += 1
        for q, item, ids, rich in page:
            name = item.question_name
            compiler.items.append(item)
            if guard:
                compiler.rules.append((name, guard))
            if rich:
                compiler.message_prompts[name], css = rich
                if css:
                    compiler.message_css[name] = css
            rows[q.id] = q, [item]
            compiler.crosswalk.append(dict(
                flow_id=visit.id, block_id=block.id, qid=q.id, export_tag=q.export_tag,
                edsl_names=[name], counter_value=first + i, visible_row_ids=ids,
            ))
        compiler.pages.append((block, start, len(compiler.items)))
        compiler.occurrences.append((block, visit.id, len(compiler.items), rows, {}, {}))
        matrix = page[-1][1]
        audit["visits"].append(dict(
            flow_id=visit.id, value=first + i, question=matrix.question_name,
            row_id=page[-1][2][0], branch_id=branch.id if branch else None,
            increment_id=write.id if write else None,
        ))
        if i < len(pages) - 1:
            done = "not (" + matrix_column_condition(matrix, stop, "==", 0) + ")"
            compiler.counter_jumps.append((matrix.question_name, done, result))
    compiler.field_windows.append((len(compiler.items), len(compiler.items)))
    compiler.items.append(counter)
    if owned:
        compiler.fields[field] = result, set()
        compiler.numeric_fields[field] = compiler.positioned_fields[field] = result
        audit["fields"] = {field: result}
    if guard:
        compiler.rules.append((result, guard))
    if recap:
        _install_recap(compiler, recap, audit, guard, uncertain, arm_guard)
        tail = [*tail[0].children[1:], *tail[1:]]
    if trial:
        # The enclosing shuffle owns the trial position, export writes
        # and inter-trial message after the decision.
        return audit
    for step in tail:
        compiler.visit(step, guard, uncertain, arm_guard=arm_guard)
    return True
