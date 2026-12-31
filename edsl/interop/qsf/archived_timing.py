"""Reopen an unused timed block with the earlier choices its page reads."""

from dataclasses import replace

from ...questions import QuestionCompute
from ...scenarios import Scenario, ScenarioList
from ...surveys.qsf_parser import FlowNode
from .first_display import static_choice_menu
from .questions import make_name
from .country import country_name_fragment, country_operand
from .logic import boolean_expression
from .piping import _TEXT
from .randomization import uses_source_order
from .treatment import random_integer_fields, writer_counts


def _field_draw(root, controllers):
    """A set of mutually exclusive alternatives must use the original pick-one."""
    if len(controllers) == 1 and not controllers[0].get("DisplayLogic"):
        return []
    values = set()
    field = None
    for raw in controllers:
        logic = raw.get("DisplayLogic")
        if not isinstance(logic, dict) or not isinstance(logic.get("0"), dict):
            return None
        test = logic["0"].get("0")
        if (
            not isinstance(test, dict) or test.get("LogicType") != "EmbeddedField"
            or test.get("Operator") != "EqualTo" or test.get("Type") != "Expression"
            or not isinstance(test.get("LeftOperand"), str) or not test["LeftOperand"]
            or not isinstance(test.get("RightOperand"), str) or not test["RightOperand"]
            or (field is not None and test["LeftOperand"] != field)
            or boolean_expression(logic, lambda term: "match" if term is test else None) != "match"
        ):
            return None
        field = test["LeftOperand"]
        values.add(test["RightOperand"])
    if len(values) < 2 or len(values) != len(controllers):
        return None
    counts = writer_counts(root)
    if sum(n for k, n in counts.items() if k.casefold() == field.casefold()) != len(values):
        return None
    for draw in root.children:
        if (
            draw.type == "randomizer" and draw.id and draw.randomizer
            and draw.randomizer.present == 1 and draw.randomizer.evenly is not None
            and len(draw.children) == len(values)
            and all(
                arm.type == "embedded_data" and not arm.children and len(arm.embedded_fields) == 1
                and arm.embedded_fields[0].name == field
                and isinstance(arm.embedded_fields[0].value, str)
                for arm in draw.children
            )
            and {arm.embedded_fields[0].value for arm in draw.children} == values
        ):
            return [draw]
    return None


def _active_context(compiler, standalone, needed, fields):
    """Replay the referenced live inputs in a separate copy of the unused task."""
    root = compiler.source.flow
    parents = [b for b in compiler.source.blocks if any(e.question_id in needed for e in b.elements)]
    if len(parents) != 1 or compiler.scripted or not compiler.literal_writes:
        return None
    parent, = parents
    visits = [node for node in root.children if node.block_id == parent.id]
    options = parent.raw.get("Options") or {}
    if (len(visits) != 1 or not uses_source_order(parent) or options.get("Looping")
            or options.get("LoopingOptions") or parent.raw.get("ReferencedBlockID")
            or any(compiler.question_placements[k] != 1 for k in needed)):
        return None
    elements, ids, boundary = [], [], None
    for element in parent.elements:
        if element.kind == "page_break":
            boundary = element
        elif element.question_id in needed:
            qid = element.question_id
            raw = compiler.raw[qid]
            if (
                element.raw.keys() - {"Type", "QuestionID"} or raw.get("QuestionType") != "MC"
                or compiler.questions[qid].type != "single_choice"
                or any(raw.get(k) for k in ("SkipLogic", "InPageDisplayLogic", "DynamicChoices", "ChoiceDisplayLogic"))
            ):
                return None
            if elements and boundary is not None:
                elements.append(boundary)
            boundary = None
            elements.append(element)
            ids.append(qid)
    if len(ids) != len(needed):
        return None
    prior = replace(
        parent, elements=elements,
        raw={**parent.raw, "BlockElements": [e.raw for e in elements]},
    )
    draws, bindings = [], {}
    for step in root.children:
        if step is visits[0]:
            break
        if step.type != "embedded_data":
            continue
        selected = [item for item in step.raw.get("EmbeddedData", [])
                    if isinstance(item, dict) and item.get("Field") in fields]
        if not selected:
            continue
        projected = replace(
            step, raw={**step.raw, "EmbeddedData": selected},
            embedded_fields=[f for f in step.embedded_fields if f.name in fields],
        )
        parsed = random_integer_fields(projected, compiler.writers)
        if not step.id or not parsed or parsed[1] or parsed[2] or any(
            compiler.writer_spellings[key.casefold()] != 1 for key in parsed[0]
        ):
            return None
        draws.append(projected)
        bindings.update(dict.fromkeys(parsed[0], step.id))
    if bindings.keys() != fields:
        return None
    source = replace(
        standalone, blocks=[prior, *standalone.blocks],
        questions=[*(compiler.questions[k] for k in ids), *standalone.questions],
        flow=replace(standalone.flow, children=[*draws, visits[0], *standalone.flow.children]),
    )
    return source, dict(block_id=parent.id, question_ids=ids, live_flow_id=visits[0].id,
                        integer_fields=bindings)


def external_choice_pipes(standalone):
    """Identify references to prior choices in the visible text of an unused page."""
    local = {q.id for q in standalone.questions}
    return {
        match[1] for question in standalone.questions
        if isinstance(question.raw_text, str)
        for match in _TEXT.finditer(question.raw_text)
        if match[2] == "ChoiceGroup/SelectedChoices" and not match[3] and match[1] not in local
    }


def timer_context(compiler, standalone, locations, active, *, piped=()):
    """Extract one required choice or one choice per arm, never an entire trash block."""
    block, = standalone.blocks
    settings = block.raw.get("Options") or {}
    if not uses_source_order(block) or settings.get("Looping") or settings.get("LoopingOptions"):
        return None
    local = {q.id for q in standalone.questions}
    needed = set(piped)
    fields = set()

    def reference(test):
        if test.get("LogicType") == "GeoIP" and (
            country_name_fragment(test) or country_operand(test) is not None
        ):
            return "country"
        if (test.get("LogicType") == "EmbeddedField" and test.get("Operator") == "EqualTo"
                and isinstance(test.get("LeftOperand"), str)):
            fields.add(test["LeftOperand"])
            return "field"
        qid = test.get("QuestionID")
        if not isinstance(qid, str):
            return None
        if qid in local:
            return "local"
        parent = compiler.raw.get(qid, {})
        locator = test.get("ChoiceLocator")
        choices = parent.get("Choices")
        if (
            test.get("LogicType") != "Question" or test.get("Type") != "Expression"
            or test.get("Operator") not in ("Selected", "NotSelected")
            or not isinstance(locator, str) or not isinstance(choices, dict)
            or locator.rsplit("/", 1)[-1] not in choices
            or locator != f"q://{qid}/SelectableChoice/{locator.rsplit('/', 1)[-1]}"
            or test.get("LeftOperand", locator) != locator
            or test.get("QuestionIDFromLocator", qid) != qid
        ):
            return None
        needed.add(qid)
        return "source"

    for qid in local:
        logic = compiler.raw[qid].get("DisplayLogic")
        if logic and not boolean_expression(logic, reference):
            return None
    if not needed or needed & compiler.duplicate_qids:
        return None
    if needed <= active and (fields or piped) and not any(locations.get(k) for k in needed):
        return _active_context(compiler, standalone, needed, fields)
    if needed & active or fields or piped:
        return None
    parents = set()
    for qid in needed:
        entries = locations.get(qid, [])
        question = compiler.questions.get(qid)
        raw = compiler.raw[qid]
        if (
            len(entries) != 1 or entries[0]["scope"] not in ("trash", "unused block")
            or not question or question.type != "single_choice" or raw.get("QuestionType") != "MC"
            or not question.validation or not question.validation.force_response
            or question.validation.type not in (None, "None")
            or any(raw.get(k) for k in (
                "QuestionJS", "SkipLogic", "DefaultChoices", "InPageDisplayLogic",
                "DynamicChoices", "ChoiceDisplayLogic", "Language", "ChoiceGroups",
            ))
            or any(not isinstance(c, dict) or c.get("TextEntry") or c.get("DisplayLogic")
                   for c in raw["Choices"].values())
        ):
            return None
        parents.add(entries[0]["block_id"])
    if len(parents) != 1:
        return None
    matches = [b for b in compiler.source.blocks if b.id in parents]
    if len(matches) != 1 or matches[0].id == block.id:
        return None
    parent, = matches
    options = parent.raw.get("Options") or {}
    if not uses_source_order(parent) or options.get("Looping") or options.get("LoopingOptions"):
        return None
    elements = [e for e in parent.elements if e.kind == "question" and e.question_id in needed]
    if len(elements) != len(needed) or any(e.raw.keys() - {"Type", "QuestionID"} for e in elements):
        return None
    ids = [e.question_id for e in elements]
    draws = _field_draw(compiler.source.flow, [compiler.raw[qid] for qid in ids])
    if draws is None:
        return None
    prior = replace(
        parent, name="Prior answers", type="standard", elements=elements,
        raw={"ID": parent.id, "Type": "Standard", "BlockElements": [e.raw for e in elements]},
    )
    source = replace(
        standalone, blocks=[prior, block],
        questions=[*(compiler.questions[k] for k in ids), *standalone.questions],
        flow=replace(standalone.flow, children=[
            *draws, FlowNode(id=None, type="block", block_id=parent.id), *standalone.flow.children,
        ]),
    )
    receipt = {"block_id": parent.id, "question_ids": ids}
    if draws:
        receipt.update(draw_flow_id=draws[0].id)
    return source, receipt


def archived_choice_history(compiler, local, locations, active):
    """Translate external checks before filling a shuffled block's page slots.

    An unused block has no predecessor in the exported flow. Each use gets
    an explicit snapshot of prior visits, independent of the new permutation.
    Only a static menu lets one question visit establish choice exposure.
    """
    block, = local.source.blocks
    options = block.raw.get("Options") or {}
    if (compiler.scripted or not local.closed_choice_inventory
            or options.get("RandomizeQuestions") != "Advanced"
            or options.get("LoopingOptions") or options.get("Looping")
            or any(e.raw.get("SkipLogic") for e in block.elements)):
        return None
    inputs, rules = {}, {}
    name = make_name("qsf_prior_choices", block.id, local.names.copy())

    def check(test):
        qid = test.get("QuestionID")
        locator = test.get("ChoiceLocator")
        op = test.get("Operator")
        if (
            test.keys() - {"Type", "LogicType", "QuestionID", "ChoiceLocator", "Operator",
                           "QuestionIDFromLocator", "QuestionIsInLoop", "LeftOperand",
                           "Conjunction", "Conjuction", "Description"}
            or test.get("Type") != "Expression" or test.get("LogicType") != "Question"
            or not isinstance(qid, str) or qid in local.raw or qid in active
            or qid in compiler.duplicate_qids or test.get("QuestionIDFromLocator", qid) != qid
            or test.get("QuestionIsInLoop") not in (None, "no")
            or op not in ("Selected", "Displayed", "NotDisplayed")
            or not isinstance(locator, str) or locator.split("/")[:-1] != ["q:", "", qid, "SelectableChoice"]
            or not static_choice_menu(compiler, qid, test)
        ):
            return None
        raw = compiler.raw[qid]
        if (raw.get("QuestionJS") or raw.get("ChoiceGroups")
                or set(raw["Choices"]) != {choice.id for choice in compiler.questions[qid].choices}):
            return None
        parent = locations.get(qid, [])
        if len(parent) != 1 or parent[0]["scope"] != "unused block":
            return None
        owner = compiler.blocks.get(parent[0]["block_id"])
        if not owner or owner.raw.get("ReferencedBlockID"):
            return None
        options = owner.raw.get("Options") or {}
        if options.get("Looping") or options.get("LoopingOptions"):
            return None
        cid = locator.rsplit("/", 1)[1]
        operand = locator if op == "Selected" else f"q://{qid}/ChoiceDisplayed/{cid}"
        if test.get("LeftOperand") != operand:
            return None
        entry = inputs.setdefault(qid, {
            "block_id": owner.id, "choice_ids": list(raw["Choices"]), "multiple": raw["Selector"].startswith("MA"),
            "selected": {}, "displayed": {},
        })
        fields = entry["selected" if op == "Selected" else "displayed"]
        if cid not in fields:
            fields[cid] = make_name("qsf_history", qid, local.scenario_field_names)
        expected = "false" if op == "NotDisplayed" else "true"
        return "'{{ " + name + ".answer." + fields[cid] + " is " + expected + " }}' == 'True'"

    for qid, raw in local.raw.items():
        if raw.get("InPageDisplayLogic") or raw.get("SkipLogic"):
            return None
        if raw.get("DisplayLogic"):
            rules[qid] = boolean_expression(raw["DisplayLogic"], check)
            if not rules[qid]:
                return None
    if not any(entry["displayed"] for entry in inputs.values()):
        return None
    local.first_display_rules.update(rules)
    # The navigator passes submitted and computed answers into ordinary
    # skip rules. Read only the declared scenario keys once before the draw.
    fields = _history_fields(inputs, set(), {})
    values = ", ".join(repr(key) + ": scenario." + key for key in fields)
    local.names.add(name)
    local.items.append(QuestionCompute(
        question_name=name, question_text="{{ {" + values + "} | tojson }}", result_type="json"
    ))
    local.field_windows.append((0, 0))
    local.scenario_list = ScenarioList([Scenario(fields)])
    local.scenario_list_method = "single_scenario"
    return inputs


def _history_fields(inputs, displayed, selected):
    fields = {}
    for qid, entry in inputs.items():
        ids = selected.get(qid, ())
        if (not isinstance(ids, (list, tuple, set, frozenset))
                or not set(ids).issubset(entry["choice_ids"])
                or (ids and qid not in displayed)
                or (not entry["multiple"] and len(ids) > 1)):
            raise ValueError(f"Invalid choices or missing visit for {qid}")
        fields.update({field: qid in displayed for field in entry["displayed"].values()})
        fields.update({field: cid in ids for cid, field in entry["selected"].items()})
    return fields


def with_choice_history(package, *, displayed, selected):
    """Return an archived timed package with a fresh entry scenario.

    Pass displayed QIDs (including unanswered prompts) and a mapping of
    QIDs to selected choice ID strings. Unrelated prior visits are ignored.
    Keep all other fields, including any attached images.
    """
    inputs = package.page_timers[0].get("choice_history") if package.page_timers else None
    if not inputs or package.scenario_list_method != "single_scenario":
        raise ValueError("Expected an archived timed block with choice history")
    if isinstance(displayed, str):
        raise ValueError("Pass a collection of displayed question IDs")
    fields = _history_fields(inputs, set(displayed), selected)
    row, = package.scenario_list
    return replace(package, scenario_list=ScenarioList([Scenario({**row, **fields})]))
