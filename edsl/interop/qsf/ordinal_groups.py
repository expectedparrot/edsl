"""Recover field values determined entirely by a full block permutation."""

import re
from dataclasses import dataclass, replace

from ...questions import QuestionCompute, SurveyMessage
from ...surveys.in_page_conditions import literal
from .counter_pages import _require, _write, compile_counter_pages
from .logic import boolean_expression
from .questions import display, is_static_choice_message, make_name
from .randomization import distinct_draw_visits, uses_source_order
from .treatment import initial_literals


def _group(node):
    _require(node.type == "group" and node.raw.keys() <= {"Type", "Flow", "Description", "FlowID"})
    return node.children


def _test(branch, field, op):
    _require(branch.type == "branch" and len(branch.children) == 1 and branch.raw.keys() <= {
        "Type", "FlowID", "Description", "BranchLogic", "Flow",
    })
    test = boolean_expression(branch.branch_logic, lambda t: t, combine=lambda *_: None)
    _require(isinstance(test, dict) and test.get("Type") == "Expression"
             and test.get("LogicType") == "EmbeddedField" and test.get("LeftOperand") == field
             and test.get("Operator") == op and not test.get("_HiddenExpression")
             and test.keys() <= {"Type", "Operator", "LogicType", "LeftOperand", "RightOperand",
                                 "Description", "_HiddenExpression"}
             and re.fullmatch(r"[1-9][0-9]{0,7}", test["RightOperand"]))
    return int(test["RightOperand"])


def _full(compiler, node):
    _require(node.type == "randomizer" and compiler.plain_draw(node)
             and len(node.children) == node.randomizer.present and len(node.children) >= 2
             and distinct_draw_visits(node))


def _schedule(compiler, draw, defaults):
    """Every arm must perform exactly the same update at its end."""
    schedule = None
    bodies = []
    for child in draw.children:
        *body, group = _group(child)
        _require(body)
        step, *cases = _group(group)
        values, increments = _write(step)
        _require(not values and cases)
        key, = increments
        _require(compiler.writer_spellings[key.casefold()] == len(draw.children) + 1)
        start = defaults[key]
        _require(re.fullmatch(r"0|[1-9][0-9]{0,7}", start))
        start = int(start)
        rows = {}
        for branch in cases:
            value = _test(branch, key, "EqualTo")
            row, extra = _write(branch.children[0])
            _require(row and not extra and value not in rows and key not in row)
            rows[value] = row
        _require(set(rows) == set(range(start + 1, start + len(draw.children) + 1)))
        keys = set(rows[start + 1])
        _require(all(set(row) == keys for row in rows.values()))
        current = key, start, rows
        _require(schedule in (None, current))
        schedule = current
        bodies.append(body)
    return schedule, bodies


def _message(text):
    """Keep each table row together in Markdown, with cells in source order."""
    _require(not re.search(r"<(?:img|embed|audio|video|script|iframe|a|object|style)\b|\{[{%#]", text, re.I))
    parts = re.split(r"(<table\b.*?</table>)", text, flags=re.S)
    output = []
    for i, part in enumerate(parts):
        if i % 2 == 0:
            _require("<table" not in part.lower())
            if body := display(part):
                output.append(body)
            continue
        _require(not re.search(r"\b(?:rowspan|colspan)\s*=|<table\b", part[6:], re.I))
        rows = []
        for tr in re.findall(r"<tr>(.*?)</tr>", part, re.S):
            cells = [display(td).replace("|", "\\|") for td in re.findall(r"<td\b[^>]*>(.*?)</td>", tr, re.S)]
            _require(cells and all(cells) and all("\n" not in cell for cell in cells))
            rows.append(cells)
        _require(rows and len({len(row) for row in rows}) == 1 and len(rows) * len(rows[0]) == part.count("<td")
                 and display(part).replace(" |", "").split() ==
                 " ".join(cell.replace("\\|", "|") for row in rows for cell in row).split())
        rows.insert(1, ["---"] * len(rows[0]))
        output.append("\n".join("| " + " | ".join(row) + " |" for row in rows))
    return "\n\n".join(output)


@dataclass(frozen=True)
class _Trial:
    counter: str
    decision_id: str
    write_id: str
    sources: dict
    branch_id: str
    visit_id: str
    block_id: str
    qid: str
    prompt: str


def _trial(compiler, arm, count, defaults):
    """A trial saves its own results and shows a break before the next trial."""
    chain = compile_counter_pages(compiler, arm, None, False, None, trial=True, check=True)
    _require(chain)
    start, *_, last = _group(arm)
    _, increments = _write(start)
    key, = increments
    _require(defaults[key] == "0" and compiler.writer_spellings[key.casefold()] == count + 1)
    decision, saves, branch = _group(last)
    _require(_test(branch, key, "LessThan") == count)
    write, = _group(saves)
    _require(write.type == "embedded_data" and not write.children)
    _require(write.raw.keys() <= {"Type", "FlowID", "EmbeddedData", "Description"})
    rows = write.raw["EmbeddedData"]
    dummy = [dict(e, Value="0") for e in rows]
    values, extra = _write(replace(write, raw={**write.raw, "EmbeddedData": dummy}))
    _require(not extra and all(compiler.writer_spellings[k.casefold()] == 1 for k in values))
    sources = {}
    for entry in rows:
        value = entry["Value"]
        field = re.fullmatch(r"\$\{e://Field/(\w+)\}", value)
        if field:
            _require(field[1] in (key, chain["field"]))
            source = ("field", field[1])
        else:
            match = re.fullmatch(r"\$\{q://([^/{}]+)/(TotalSum|ChoiceGroup/SelectedChoices)\}", value)
            _require(match and match[1] in chain["controls"])
            raw = compiler.raw[match[1]]
            _require(raw.get("Validation", {}).get("Settings", {}).get("ForceResponse") == "ON")
            if match[2] == "TotalSum":
                _require(raw["QuestionType"] == "Slider" and len(raw["Choices"]) == 1)
            else:
                _require(raw["QuestionType"] == "MC" and raw["Selector"] in ("SAVR", "SAHR"))
            source = (match[2], match[1])
        sources[entry["Field"]] = source
    visit, = branch.children
    _require(visit.type in ("block", "standard") and visit.raw.keys() <= {"Type", "ID", "FlowID"})
    block = compiler.blocks[visit.block_id]
    _require(uses_source_order(block) and not (block.raw.get("Options") or {}).get("Looping"))
    element, = block.elements
    qid = element.question_id
    _require(element.kind == "question" and element.raw.keys() <= {"Type", "QuestionID"}
             and qid not in compiler.duplicate_qids)
    raw = compiler.raw[qid]
    _require(raw["QuestionType"] == "MC" and raw.get("ChoiceOrder") == [] and not raw.get("DisplayLogic")
             and is_static_choice_message(dict(raw, QuestionText="message")))
    prompt = _message(raw["QuestionText"])
    token = "${e://Field/" + key + "}"
    _require(token in prompt and "${" not in prompt.replace(token, "") and "$e{" not in prompt)
    return _Trial(key, decision.id, write.id, sources, branch.id, visit.id, block.id, qid, prompt)


def _compute(compiler, key, flow_id, expression, *, text=False):
    name = make_name("qsf_" + key, flow_id, compiler.names)
    compiler.field_windows.append((len(compiler.items), len(compiler.items)))
    compiler.items.append(QuestionCompute(
        question_name=name, question_text="{{ " + expression + " }}",
        **({"result_type": "text"} if text else {}),
    ))
    return name


def _order(compiler, draw):
    return (make_name("qsf_order", draw.id, compiler.names),
            {id(c): make_name("qsf_block", c.id, compiler.names) for c in draw.children})


def _position(order, label):
    return f"run.block_positions[{order!r}][{label!r}]"


def _trials(compiler, draw, trials):
    order, labels = _order(compiler, draw)

    def visit_arm(index):
        arm = draw.children[index]
        label = labels[id(arm)]
        trial = trials[index]
        key, qid = trial.counter, trial.qid
        block = compiler.blocks[trial.block_id]
        position = _compute(compiler, key, arm.id, _position(order, label))
        start = len(compiler.crosswalk)
        audit = compile_counter_pages(compiler, arm, None, False, None, trial=True)
        records = {row["qid"]: row["edsl_names"] for row in compiler.crosswalk[start:]
                   if row["flow_id"] == trial.decision_id}
        items = {q.question_name: q for q in compiler.items}
        saved = {}
        for field, (kind, source) in trial.sources.items():
            if kind == "field":
                name = {key: position, audit["field"]: audit["result"]}.get(source)
            else:
                names = records.get(source, [])
                name = names[0] if len(names) == 1 else None
                expected = "numerical" if kind == "TotalSum" else "multiple_choice"
                if name and items[name].question_type != expected:
                    name = None
            if not name:
                compiler.report(trial.write_id, "EmbeddedData", "Trial export has no single submitted answer")
                continue
            saved[field] = name

        question = compiler.questions[qid]
        name = make_name(question.export_tag, qid, compiler.names)
        token = "${e://Field/" + key + "}"
        text = trial.prompt.replace(token, "{{ " + position + ".answer }}")
        item = SurveyMessage(question_name=name, question_text=text)
        i = len(compiler.items)
        compiler.items.append(item)
        compiler.pages.append((block, i, i + 1))
        compiler.occurrences.append((block, trial.visit_id, i + 1, {qid: (question, [item])}, {}, {}))
        compiler.rules.append((name, "{{ " + position + ".answer }} >= " + str(len(trials))))
        compiler.referenced[qid] += 1
        compiler.crosswalk.append(dict(flow_id=trial.visit_id, block_id=block.id, qid=qid,
                                       export_tag=question.export_tag, edsl_names=[name]))
        compiler.assignments.append(dict(
            kind="trial_position", flow_id=trial.branch_id, order=order, block=label, field=key, position=position,
            message=name, write_id=trial.write_id, export_answers=saved, trial_id=arm.id,
        ))

    compiler.shuffle_flow_blocks(draw, None, visit_round=visit_arm, named_order=(order, labels))


def compile_ordinal_groups(compiler, init, draw):
    """Translate identical end-of-group updates into reads of the saved permutation."""
    if not compiler.literal_writes or not draw.children or draw.children[0].type != "group":
        return False
    try:
        _full(compiler, draw)
        root = compiler.execution_flow.children
        index = next(i for i, n in enumerate(root) if n is draw)
        _require(index > 0 and root[index - 1] is init)
        defaults = initial_literals(init)
        _require(defaults and init.raw.keys() <= {"Type", "FlowID", "Description", "EmbeddedData"})
        _require(not any(k in compiler.fields for k in defaults))
        recipients = {e["Field"] for e in init.raw["EmbeddedData"] if e.get("Type") == "Recipient"}
        (key, start, schedule), bodies = _schedule(compiler, draw, defaults)
        fields = set(schedule[start + 1])
        _require(fields <= defaults.keys() | recipients and not fields.intersection(compiler.fields))
        _require(all(compiler.writer_spellings[k.casefold()] == compiler.writers[k] for k in fields))
        _require(len(defaults) + len(recipients) == len(init.raw["EmbeddedData"]))
        _require(not (defaults.keys() & recipients) and recipients <= fields)
        _require(all(k.isidentifier() and not k.startswith("_") for k in recipients))
        _require(len(fields) == len({k.casefold() for k in fields}))
        # A subsequent conditional overwrite may use the last value as
        # its fallback. Require complete writer coverage before binding it.
        conditional = set()
        for step in root[index + 1:]:
            for branch in step.children if step.type == "group" else [step]:
                if branch.type == "branch" and len(branch.children) == 1:
                    row = initial_literals(branch.children[0]) or {}
                    if row and row.keys() <= fields:
                        conditional.update(row)
        # Each of N arms has N cases and each writes every field once.
        expected = 1 + len(bodies) ** 2
        for field in fields:
            _require(compiler.writers[field] == expected + int(field in conditional))
        # Other initial literals can be used by a local row gate. Keep
        # the complete original declaration in the assignment report.
        trials = {}
        intros = {}
        for body in bodies:
            for step in body:
                if step.type == "randomizer":
                    _full(compiler, step)
                    specs = [_trial(compiler, arm, len(step.children), defaults) for arm in step.children]
                    _require(len({spec.counter for spec in specs}) == 1)
                    trials[id(step)] = specs
                else:
                    _require(step.type in ("block", "standard")
                             and step.raw.keys() <= {"Type", "ID", "FlowID"})
                    for element in compiler.blocks[step.block_id].elements:
                        qid = element.question_id
                        raw = compiler.raw.get(qid, {})
                        text = raw.get("QuestionText") or ""
                        if any("${e://Field/" + f + "}" in text for f in fields):
                            _require(raw["QuestionType"] == "DB" and raw.get("Selector") == "TB")
                            # Preserve the regular text conversion for ordinary prompts.
                            if "<table" in text:
                                intros[qid] = _message(text)
    except (ValueError, TypeError, AttributeError, KeyError, StopIteration):
        return False

    order, labels = _order(compiler, draw)

    def visit_arm(index):
        arm, body = draw.children[index], bodies[index]
        label = labels[id(arm)]
        pos = _position(order, label)
        readers = {}
        for field in sorted(fields):
            first = literal(defaults[field]) if field in defaults else (
                f"(scenario | default({{}}))[{field!r}] | default('', true)"
            )
            choices = [first] + [literal(schedule[j][field]) for j in range(start + 1, start + len(bodies))]
            expression = "[" + ", ".join(choices) + f"][{pos} - 1] | verbatim"
            name = _compute(compiler, field, arm.id, expression, text=True)
            if field in recipients:
                compiler.recipient_fields.add(field)
            readers[field] = name
            compiler.fields[field] = name, set()
            compiler.positioned_fields[field] = name
        for step in body:
            if step.type == "randomizer":
                _trials(compiler, step, trials[id(step)])
            else:
                compiler.visit(step)
        for field in readers:
            compiler.fields.pop(field)
            compiler.positioned_fields.pop(field)
            compiler.recipient_fields.discard(field)
        compiler.assignments.append(dict(
            kind="ordinal_fields", flow_id=arm.id, order=order, block=label, counter=key,
            start=start, fields=readers, recipient_inputs=sorted(fields & recipients),
            initial={k: defaults[k] for k in sorted(fields) if k in defaults},
            schedule={str(k): v for k, v in schedule.items()},
        ))

    original = compiler.questions
    compiler.questions = {**original, **{qid: replace(original[qid], raw_text=text) for qid, text in intros.items()}}
    try:
        compiler.shuffle_flow_blocks(draw, None, visit_round=visit_arm, named_order=(order, labels))
    finally:
        compiler.questions = original
    terminal = {**schedule[start + len(bodies)], key: str(start + len(bodies))}
    compiler.conditional_fields.update(conditional)
    final = {}
    for field, value in terminal.items():
        name = _compute(compiler, field, draw.id, literal(value), text=True)
        final[field] = name
        compiler.fields[field] = name, {value}
        compiler.positioned_fields[field] = name
    compiler.assignments.append(dict(kind="ordinal_result", flow_id=draw.id, fields=final,
                                     values=terminal, initializer=init.id, defaults=defaults, order=order))
    return True
