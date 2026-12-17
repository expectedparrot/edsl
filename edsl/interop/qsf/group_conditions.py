"""Prove when a question will have been answered inside a full group shuffle."""

from ...questions import QuestionCompute
from .logic import boolean_expression
from .questions import make_name
from .randomization import block_arm_steps, question_layout, uses_source_order


def _fixed_sources(compiler, step, *, allow_permutation=False):
    """Return questions on a direct, unsampled block without skips."""
    if step.type not in ("block", "standard"):
        return []
    block = compiler.blocks.get(step.block_id)
    if not block:
        return []
    if not uses_source_order(block):
        if not allow_permutation:
            return []
        # A complete permutation guarantees membership even though the
        # position of the attention check within its page can vary.
        try:
            block, draw = question_layout(block, compiler.raw, reserved_ids=compiler.reserved_question_ids)
        except ValueError:
            return []
        if not draw or draw.by_placement or draw.count != len(draw.qids) or draw.sample_page is not None:
            return []
    options = block.raw.get("Options") or {}
    if (
        options.get("LoopingOptions") or options.get("BlockRandomization")
        or options.get("Looping") not in (None, False, "false", "None")
    ):
        return []
    ids = []
    for element in block.elements:
        qid = element.question_id
        raw = compiler.raw.get(qid, {})
        if element.raw.get("SkipLogic") or raw.get("SkipLogic"):
            return []
        if raw.get("QuestionType") == "Timing":
            # Auto-advance can leave a required control unanswered.
            if str((raw.get("Configuration") or {}).get("MaxSeconds", 0)) != "0":
                return []
        if element.kind == "question" and not (raw.get("DisplayLogic") or raw.get("InPageDisplayLogic")):
            ids.append(qid)
    return ids


def _has_jump(compiler, step):
    block = compiler.blocks.get(step.block_id)
    if block and any(
        e.raw.get("SkipLogic") or compiler.raw.get(e.question_id, {}).get("SkipLogic")
        for e in block.elements
    ):
        return True
    return any(_has_jump(compiler, child) for child in step.children)


def _guaranteed_visits(compiler, step, qid):
    """A pick-one covers the source only if every alternative includes it once."""
    if step.type in ("block", "standard"):
        return int(_fixed_sources(compiler, step).count(qid) == 1)
    if step.type != "randomizer" or step.randomizer.present != 1:
        return 0
    for arm in step.children:
        steps = block_arm_steps(arm, compiler.blocks, compiler.allocation_scope, nested=True)
        if sum(_fixed_sources(compiler, child).count(qid) for child in steps) != 1:
            return 0
    return len(step.children)


def _required_slider(compiler, test):
    """A required single slider has a value, including zero, after its page."""
    qid = test.get("QuestionID")
    question = compiler.questions.get(qid)
    raw = compiler.raw.get(qid, {})
    if (
        not question or raw.get("QuestionType") != "Slider"
        or not question.validation or question.validation.force_response is not True
        or question.validation.raw.get("ForceResponseType") not in (None, "ON")
        or len(question.choices) != 1
        or raw.get("DefaultChoices") not in (None, False, "False", "false", {})
        or (raw.get("Configuration") or {}).get("NotApplicable")
        or test.get("Operator") not in ("Empty", "NotEmpty")
        or test.get("RightOperand") not in (None, "")
    ):
        return False
    locator = f"q://{qid}/ChoiceNumericEntryValue/{question.choices[0].id}"
    return compiler.valid_entry_locator(test, qid, locator)


def branch_draw_condition(compiler, branch, draw, arm):
    """Prove a direct screener precedes this inner permutation on every visit.

    The same block can occur in another treatment. The branch visitor will
    resolve the actual answer and locator against its own placement. Never
    carry this permission across a movable sibling or into a sampled draw.
    """
    if not compiler.closed_inventory:
        return False
    local = set()
    for step in branch.children:
        if step is draw:
            break
        if _has_jump(compiler, step):
            return False
        local.update(_fixed_sources(compiler, step, allow_permutation=True))
    else:
        return False
    if not local:
        return False
    # Any additional visit in this branch could change the last submitted
    # answer. In particular, a shuffled sibling has no fixed position.
    pending = list(branch.children)
    seen = set()
    while pending:
        step = pending.pop()
        pending.extend(step.children)
        block = compiler.blocks.get(step.block_id)
        if block:
            for item in block.elements:
                if item.question_id in seen:
                    local.discard(item.question_id)
                seen.add(item.question_id)

    def earlier_choice(test):
        qid = test.get("QuestionID")
        if (
            test.get("Type") == "Expression" and test.get("LogicType") == "Question"
            and isinstance(qid, str) and qid in local and qid not in compiler.duplicate_qids
            and compiler.raw.get(qid, {}).get("QuestionType") == "MC"
            and test.get("Operator") in ("Selected", "NotSelected")
        ):
            return True
        return None

    return boolean_expression(arm.branch_logic, earlier_choice, lambda _, parts: all(parts))


def preceding_slider_test(compiler, group, draw, branch):
    """Defer comparisons with a fixed slider before a nested permutation.

    At outer-draw preflight the slider has no native name yet. Only direct
    earlier blocks in the same group can supply the value. The inner draw
    must still compile the actual numerical test after those blocks run.
    """
    if not compiler.closed_inventory:
        return False
    sources = set()
    for step in group.children:
        if step is draw:
            break
        if _has_jump(compiler, step):
            return False
        sources.update(_fixed_sources(compiler, step))
    else:
        return False

    def comparison(test):
        qid = test.get("QuestionID")
        if (
            test.get("Type") == "Expression" and test.get("LogicType") == "Question"
            and isinstance(qid, str) and qid in sources and qid not in compiler.duplicate_qids
            and compiler.question_placements[qid] == 1
            and compiler.raw[qid].get("QuestionType") == "Slider"
            and compiler.numeric_row_locator(test)
            and test.get("Operator") in ("LessThan", "LessThanOrEqual", "GreaterThan", "GreaterThanOrEqual")
        ):
            return True
        return None

    return boolean_expression(branch.branch_logic, comparison, lambda _, parts: all(parts))


def group_condition(compiler, shuffle, group, branch, positions):
    """Defer local answers until their visit, or prove a sibling presence check."""
    if not compiler.closed_inventory:
        return False
    local = set()
    for earlier in group.children:
        if earlier is branch:
            break
        local.update(_fixed_sources(compiler, earlier, allow_permutation=True))

    def question_test(test):
        qid = test.get("QuestionID")
        if (
            test.get("Type") == "Expression" and test.get("LogicType") == "Question"
            and isinstance(qid, str) and compiler.question_placements[qid]
        ):
            return test
        return None

    def local_choice(test):
        if not question_test(test):
            return None
        qid = test["QuestionID"]
        if (
            qid in local and compiler.question_placements[qid] == 1
            and compiler.raw.get(qid, {}).get("QuestionType") in ("MC", "Matrix")
            and (test.get("Operator") in ("Selected", "NotSelected") or (
                compiler.raw[qid]["QuestionType"] == "Matrix"
                and test.get("Operator") in ("Displayed", "NotDisplayed")
            ))
        ):
            return True
        return None

    # Check only the dependencies here. The actual visit still translates
    # every choice and validates its locator against the compiled answers.
    if boolean_expression(branch.branch_logic, local_choice, lambda _, parts: all(parts)):
        return True

    test = boolean_expression(branch.branch_logic, question_test, lambda *_: None)
    if positions is None or not test or not _required_slider(compiler, test):
        return False
    qid = test["QuestionID"]
    for sibling in shuffle.children:
        if sibling is group:
            continue
        # A forward jump in a different block of the source group could
        # bypass the required page even though the group itself came first.
        if _has_jump(compiler, sibling):
            continue
        steps = sibling.children if sibling.type == "group" else [sibling]
        if any(
            _guaranteed_visits(compiler, step, qid) == compiler.question_placements[qid]
            for step in steps
        ):
            positions.append((branch, group, sibling, test))
            return True
    return False


def bind_positions(compiler, node, positions, guard):
    """Compute relative order once, before either movable group can run."""
    if not positions:
        return None, {}, []
    order = make_name("qsf_order", node.id, compiler.names)
    labels = {id(c): make_name("qsf_block", c.id, compiler.names) for c in node.children}
    tests = []
    for branch, group, sibling, test in positions:
        name = make_name("qsf_precedes", branch.id, compiler.names)
        current, source = labels[id(group)], labels[id(sibling)]
        view = f"run.block_positions[{order!r}]"
        earlier = f"{view}[{source!r}] < {view}[{current!r}]"
        index = len(compiler.items)
        compiler.items.append(QuestionCompute(
            question_name=name, result_type="text",
            question_text="{{ 'yes' if " + earlier + " else 'no' }}",
        ))
        compiler.field_windows.append((index, index))
        if guard:
            compiler.rules.append((name, guard))
        expected = "yes" if test["Operator"] == "NotEmpty" else "no"
        answer = "{{ " + name + ".answer if " + name + " else 'None' }}"
        tests.append((branch, answer + " == " + repr(expected)))
        compiler.assignments.append(dict(
            kind="block_precedence", flow_id=branch.id, order=order,
            question=name, source_block=source, target_block=current,
            source_qid=test["QuestionID"], operator=test["Operator"],
        ))
    return order, labels, tests


def valid_sources(compiler, positions, locations):
    """Check that every promised slider became a required response in Humanize."""
    for _, _, _, test in positions:
        qid = test["QuestionID"]
        visits = 0
        for _, _, _, rows, eligibility, _ in locations:
            if qid not in rows:
                continue
            item = compiler.numeric_row_item(test, rows[qid])
            if item is None or qid in eligibility or compiler.slider_settings[item.question_name].get("optional", True):
                return False
            visits += 1
        if visits != compiler.question_placements[qid]:
            return False
    return True
