"""Resolve exposure and selection tests across shuffled blocks."""

from ...questions import QuestionCompute
from .group_conditions import _has_jump
from .logic import boolean_expression
from .questions import make_name
from .randomization import question_layout, uses_source_order
from .treatment import exclude_when


def shuffled_sources(compiler, draw):
    """Index unique questions in a full permutation of plain sibling blocks."""
    if (
        not compiler.closed_inventory or compiler.scripted
        or draw.randomizer.present != len(draw.children) or _has_jump(compiler, draw)
    ):
        return {}
    owners = {}
    for arm in draw.children:
        block = compiler.blocks.get(arm.block_id)
        if arm.type not in ("block", "standard") or not block or compiler.block_placements[block.id] != 1:
            return {}
        options = block.raw.get("Options") or {}
        if (
            not uses_source_order(block) or options.get("LoopingOptions") or options.get("BlockRandomization")
            or options.get("Looping") not in (None, False, "false", "None")
        ):
            return {}
        for element in block.elements:
            qid = element.question_id
            if element.kind == "question" and compiler.question_placements[qid] == 1:
                owners[qid] = (id(draw), block.id)
    return owners


def prior_selection(compiler, qid, test):
    """A positive test on a sibling choice is false until that block has run."""
    source = test.get("QuestionID")
    if not isinstance(source, str):
        return None
    here = compiler.shuffled_sources.get(qid)
    there = compiler.shuffled_sources.get(source)
    if (
        not here or not there or here[0] != there[0] or here[1] == there[1]
        or test.get("Type") != "Expression" or test.get("LogicType") != "Question"
        or test.get("Operator") != "Selected" or test.get("QuestionIDFromLocator", source) != source
        or test.get("RightOperand") not in (None, "")
        or compiler.raw.get(source, {}).get("QuestionType") != "MC"
    ):
        return None
    answer = compiler.earlier_answers.get(source)
    if not answer or len(answer[1]) != 1 or answer[1][0].question_type != "multiple_choice":
        return None
    # A mixed Selected / NotSelected predicate on the same source must
    # remain under review. An unseen choice is not an explicit rejection.
    if not boolean_expression(
        compiler.raw[qid].get("DisplayLogic"),
        lambda term: "True" if term.get("QuestionID") != source or term.get("Operator") == "Selected" else None,
    ):
        return None
    match = compiler.answer_test(test, answer, allow_missing=True)
    if match:
        return answer[1][0].question_name, match
    return None


def _references(logic):
    """Only a conjunction of exact, static choice-exposure checks qualifies."""
    refs = {}

    def check(term):
        qid = term.get("QuestionID")
        locator = term.get("ChoiceLocator")
        if (
            term.keys()
            - {
                "Type",
                "LogicType",
                "QuestionID",
                "ChoiceLocator",
                "Operator",
                "QuestionIDFromLocator",
                "QuestionIsInLoop",
                "LeftOperand",
                "Conjunction",
                "Conjuction",
                "Description",
            }
            or term.get("Type") != "Expression"
            or term.get("LogicType") != "Question"
            or term.get("Operator") != "NotDisplayed"
            or not isinstance(qid, str)
            or qid in refs
            or not isinstance(locator, str)
            or locator.split("/")[:-1] != ["q:", "", qid, "SelectableChoice"]
            or term.get("QuestionIsInLoop") not in (None, "no")
            or term.get("QuestionIDFromLocator", qid) != qid
            or term.get("LeftOperand")
            != locator.replace("/SelectableChoice/", "/ChoiceDisplayed/")
        ):
            return None
        refs[qid] = term
        return True

    if boolean_expression(logic, check, lambda op, parts: op == "and" and all(parts)):
        return refs
    return None


def static_choice_menu(compiler, qid, test):
    question = compiler.questions.get(qid)
    if question is None:
        return False
    raw = compiler.raw[qid]
    choices = raw.get("Choices")
    cid = test["ChoiceLocator"].rsplit("/", 1)[-1]
    return (
        raw.get("QuestionType") == "MC"
        and raw.get("Selector") in ("SAVR", "SAHR", "MAVR", "MAHR")
        and isinstance(choices, dict)
        and cid in choices
        and cid in {choice.id for choice in question.choices}
        and all(
            isinstance(c, dict) and not c.keys() - {"Display", "Image", "GraphicSize"}
            for c in choices.values()
        )
        and not any(
            raw.get(k)
            for k in (
                "DynamicChoices",
                "DynamicChoicesData",
                "ChoiceDisplayLogic",
                "CarryForwardChoices",
                "Randomization",
                "AnswerRandomization",
                "InPageDisplayLogic",
            )
        )
    )


def first_display(compiler, draw, guard):
    """A mutually exclusive set of copies appears in its first eligible block.

    A single one-way check also works if the other copy has no display rule.
    Position is measured at entry. No check reads a future answer or assumes
    that an optional question was hidden because its answer is blank.
    """
    if (
        not compiler.closed_inventory
        or compiler.scripted
        or draw.randomizer.present != len(draw.children)
        or _has_jump(compiler, draw)
    ):
        return None
    owners, gates, blocks, tests = {}, {}, [], {}
    for index, arm in enumerate(draw.children):
        step = arm
        if arm.type == "branch":
            if len(arm.children) != 1:
                return None
            (step,) = arm.children
        if step.type not in ("block", "standard"):
            return None
        block = compiler.blocks.get(step.block_id)
        if not block or compiler.block_placements[block.id] != 1:
            return None
        blocks.append(block)
        for element in block.elements:
            if element.kind != "question":
                continue
            qid = element.question_id
            raw = compiler.raw.get(qid)
            if not raw or compiler.question_placements[qid] != 1:
                return None
            owners[qid] = index
            if raw.get("DisplayLogic") and not raw.get("InPageDisplayLogic"):
                refs = _references(raw["DisplayLogic"])
                if refs:
                    tests[qid] = refs
    if not tests:
        return None

    for current, refs in tests.items():
        group = set(refs) | {current}
        for source, test in refs.items():
            if (
                source not in owners
                or owners[source] == owners[current]
                or not static_choice_menu(compiler, source, test)
            ):
                return None
            if not compiler.raw[source].get("DisplayLogic") and len(refs) == 1:
                continue
            if source not in tests or set(tests[source]) | {source} != group:
                return None
    for index, block in enumerate(blocks):
        arm = draw.children[index]
        if arm.type == "branch":
            gates[index] = compiler.branch_condition(arm.branch_logic)
            if not gates[index]:
                return None
        try:
            _, plan = question_layout(block, compiler.raw, fixed_eligibility=tests)
        except ValueError:
            return None
        if plan and plan.count != len(plan.qids):
            return None
        opts = block.raw.get("Options") or {}
        if (
            opts.get("BlockRandomization")
            or opts.get("LoopingOptions")
            or opts.get("Looping") not in (None, False, "false", "None")
        ):
            return None
        config = opts.get("Randomization")
        layout = config.get("Advanced") if isinstance(config, dict) else None
        if isinstance(layout, dict) and layout.get("Undisplayed"):
            return None

    order = make_name("qsf_order", draw.id, compiler.names)
    labels, positions = {}, {}
    start = len(compiler.items)
    for index, arm in enumerate(draw.children):
        label = labels[id(arm)] = make_name("qsf_block", arm.id, compiler.names)
        name = positions[label] = make_name(
            "qsf_eligible_position", arm.id, compiler.names
        )
        compiler.items.append(
            QuestionCompute(
                question_name=name,
                question_text="{{ run.block_positions["
                + repr(order)
                + "]["
                + repr(label)
                + "] }}",
            )
        )
        skip = exclude_when(guard, f"not ({gates[index]})") if index in gates else guard
        if skip:
            compiler.rules.append((name, skip))
    compiler.field_windows.append((start, len(compiler.items) - 1))

    def rank(qid):
        name = positions[labels[id(draw.children[owners[qid]])]]
        return "{{ " + name + ".answer if " + name + " else 0 }}"

    for current, refs in tests.items():
        compiler.first_display_rules[current] = " and ".join(
            f"({rank(source)} == 0 or {rank(current)} < {rank(source)})"
            for source in refs
        )
    compiler.assignments.append(
        dict(
            kind="first_eligible_display",
            flow_id=draw.id,
            order=order,
            positions=positions,
            sources={qid: list(refs) for qid, refs in tests.items()},
        )
    )
    return order, labels
