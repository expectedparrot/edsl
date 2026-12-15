"""Translate shuffled rounds that retire one eligible topic per visit."""

import json
from collections import Counter, defaultdict
from dataclasses import replace

from ...questions import QuestionCompute
from ...sharedstate import SharedState, SharedStateMap, balanced_allocator, current
from .logic import boolean_expression, question_exposure
from .questions import make_name
from .randomization import block_arm_steps, question_layout
from .treatment import initial_literals


def _flag(test, operator="EqualTo"):
    if (
        test.keys()
        - {
            "Type",
            "LogicType",
            "Operator",
            "LeftOperand",
            "RightOperand",
            "Description",
            "_HiddenExpression",
        }
        or test.get("Type") != "Expression"
        or test.get("LogicType") != "EmbeddedField"
        or test.get("Operator") != operator
        or test.get("_HiddenExpression")
        or not isinstance(test.get("LeftOperand"), str)
    ):
        return None
    return test["LeftOperand"], test.get("RightOperand")


def _parse(compiler, defaults, outer):
    if (
        not compiler.allocation_scope
        or not compiler.literal_writes
        or defaults.type != "embedded_data"
        or outer.type != "randomizer"
        or not compiler.plain_draw(outer)
        or outer.randomizer.evenly is None
        or outer.randomizer.present != len(outer.children)
        or len(outer.children) < 2
    ):
        return None
    initial = initial_literals(defaults)
    if (
        not initial
        or len(initial) != len(outer.children)
        or len(initial) != len(defaults.raw["EmbeddedData"])
        or not compiler.supports_positioned_literal(defaults)
    ):
        return None
    flags = {key.casefold() for key in initial}
    counts = Counter()
    for key, count in compiler.writers.items():
        counts[key.casefold()] += count
    if len(flags) != len(initial) or any(
        key.startswith("Q_") or counts[key.casefold()] != len(initial) + 1
        for key in initial
    ):
        return None

    def steps(group, children):
        body = replace(group, type="group", children=children, raw={"Type": "Group"})
        result = block_arm_steps(body, compiler.blocks, compiler.allocation_scope)
        if any(
            key.casefold() in flags
            for step in result
            for key in compiler.arm_field_references(step)
        ):
            return []
        return result

    rounds, final = [], {}
    group_keys = {"Type", "FlowID", "Description", "Flow"}
    for child in outer.children:
        prefix, draw = [], child
        if child.type == "group":
            if child.raw.keys() - group_keys or not child.children:
                return None
            *intro, draw = child.children
            if intro:
                prefix = steps(child, intro)
                if not prefix:
                    return None
        if (
            draw.type != "randomizer"
            or not compiler.plain_draw(draw)
            or draw.randomizer.evenly is None
            or draw.randomizer.present != 1
            or len(draw.children) != len(initial)
        ):
            return None
        choices = {}
        for arm in draw.children:
            if (
                arm.type != "branch"
                or arm.raw.keys() - group_keys - {"BranchLogic"}
                or len(arm.children) < 2
            ):
                return None
            match = boolean_expression(arm.branch_logic, _flag, lambda *_: None)
            if not match:
                return None
            key, available = match
            write = arm.children[-1]
            values = initial_literals(write)
            if (
                key not in initial
                or key in choices
                or initial[key] != available
                or not values
                or set(values) != {key}
                or len(write.raw["EmbeddedData"]) != 1
                or not compiler.supports_positioned_literal(write)
                or values[key].casefold() == available.casefold()
                or final.setdefault(key, values[key]) != values[key]
            ):
                return None
            body = steps(arm, arm.children[:-1])
            if not body:
                return None
            choices[key] = (arm, body)
        rounds.append((prefix, draw, choices))
    return initial, rounds, final


def compile_distinct_rounds(compiler, defaults, outer):
    """Reserve at each draw in the respondent's actual shuffled order."""
    parsed = _parse(compiler, defaults, outer)
    if not parsed:
        return False
    initial, rounds, final = parsed
    compiler.bind_positioned_literals(defaults, initial)
    _compile_rounds(compiler, outer, rounds, list(initial), final)
    # No page inside the shuffle reads a flag. On reaching the end of a
    # complete permutation each flag has exactly one authored write.
    compiler.bind_positioned_literals(replace(defaults, id=outer.id), final)
    compiler.assignments[-1]["kind"] = "round_completion"
    return True


def _display_gate(logic, questions):
    """Match ANDed NotDisplayed tests or a single positive self-test."""

    def exposure(test):
        match = question_exposure(test, questions)
        return [match] if match else None

    def join(op, parts):
        if op == "and":
            return [item for part in parts for item in part]
        return None

    tests = boolean_expression(logic, exposure, join)
    if not tests:
        return None
    if len(tests) == 1 and tests[0][1] == "Displayed":
        return (tests[0][0],), True
    if all(op == "NotDisplayed" for _, op in tests):
        return tuple(sorted(qid for qid, _ in tests)), False
    return None


def compile_display_rounds(compiler, outer):
    """Draw once per shuffled round from mutually exclusive story variants."""
    if (
        outer.type != "randomizer"
        or not compiler.allocation_scope
        or compiler.scripted
        or not compiler.plain_draw(outer)
        or outer.randomizer.evenly is None
        or outer.randomizer.present != len(outer.children)
        or len(outer.children) < 2
    ):
        return False

    rounds = []
    markers = {}
    pool_sizes = Counter()
    unreachable = set()
    for draw in outer.children:
        if (
            draw.type != "randomizer"
            or not compiler.plain_draw(draw)
            or draw.randomizer.present != 1
            or draw.randomizer.evenly is None
            or len(draw.children) < 2
        ):
            return False
        blocked_keys = set()
        choices = {}
        for arm in draw.children:
            if (
                arm.type != "branch"
                or arm.raw.keys()
                - {"Type", "FlowID", "Description", "Flow", "BranchLogic"}
                or len(arm.children) != 1
            ):
                return False
            gate = _display_gate(arm.branch_logic, compiler.questions)
            if gate is None:
                return False
            key, blocked = gate
            if key in choices or len(set(key)) != len(key):
                return False
            # A page requiring its own prior display has no first visit.
            # Check below that this is its only gate at every placement.
            if blocked:
                if not compiler.closed_inventory:
                    return False
                blocked_keys.add(key)
            step = arm.children[0]
            if step.type not in ("block", "standard") or not block_arm_steps(
                step, compiler.blocks, compiler.allocation_scope, nested=True
            ):
                return False
            choices[key] = (arm, [step])
        # A topic may have several versions. Every marker for every
        # version must retire exactly the same topic in the same pool.
        pool = frozenset(choices)
        pool_sizes[pool] += 1
        if len(pool - blocked_keys) < max(2, pool_sizes[pool]):
            return False
        for key in choices:
            for qid in key:
                identity = (key, pool, key in blocked_keys)
                if markers.setdefault(qid, identity) != identity:
                    return False
        unreachable.update(blocked_keys)
        rounds.append(([], draw, choices))

    # Prove that visiting any variant displays exactly its own marker.
    # No earlier or independent placement may change a topic's availability.
    placements = Counter()
    for _, _, choices in rounds:
        for key, (_, (step,)) in choices.items():
            block = compiler.blocks[step.block_id]
            options = block.raw.get("Options") or {}
            if any(
                options.get(k)
                for k in ("LoopingOptions", "Looping", "BlockRandomization")
            ):
                return False
            try:
                block, layout = question_layout(block, compiler.raw)
            except ValueError:
                return False
            if layout and layout.count != len(layout.qids):
                return False
            if any(
                e.raw.get("SkipLogic")
                or compiler.raw.get(e.question_id, {}).get("SkipLogic")
                for e in block.elements
            ):
                return False
            questions = [e.question_id for e in block.elements if e.kind == "question"]
            if (
                not questions
                or questions[0] not in key
                or markers.keys() & set(questions[1:])
            ):
                return False
            marker = questions[0]
            raw = compiler.raw.get(marker, {})
            if (
                raw.get("QuestionType") != "DB"
                or raw.get("Selector") != "TB"
                or raw.get("DisplayLogic")
                or raw.get("InPageDisplayLogic")
            ):
                return False
            placements[marker] += 1
    if any(
        placements[q] != compiler.question_placements[q] or not placements[q]
        for q in markers
    ):
        return False
    _compile_rounds(compiler, outer, rounds, None, unreachable=unreachable)
    return True


def compile_unseen_rounds(compiler, outer):
    """Recognize shuffled topic pools whose own branches set a seen flag."""
    if (
        outer.type != "randomizer"
        or not compiler.allocation_scope
        or not compiler.literal_writes
        or not compiler.plain_draw(outer)
        or outer.randomizer.evenly is None
        or outer.randomizer.present != len(outer.children)
        or len(outer.children) < 2
    ):
        return False

    allowed = {"Type", "FlowID", "Description", "Flow"}
    pools, final, rounds = {}, {}, []
    counts = Counter()
    for draw in outer.children:
        if (
            draw.type != "randomizer"
            or not compiler.plain_draw(draw)
            or draw.randomizer.present != 1
            or draw.randomizer.evenly is None
            or len(draw.children) < 2
        ):
            return False
        choices = {}
        for arm in draw.children:
            if arm.type != "branch" or arm.raw.keys() - allowed - {"BranchLogic"}:
                return False
            match = boolean_expression(
                arm.branch_logic, lambda t: _flag(t, "NotEqualTo"), lambda *_: None
            )
            if not match:
                return False
            key, marker = match
            children = arm.children
            if len(children) == 1 and children[0].type == "group":
                if children[0].raw.keys() - allowed:
                    return False
                children = children[0].children
            if len(children) != 2:
                return False
            step, write = children
            if (
                not marker
                or key in choices
                or key.startswith("Q_")
                or initial_literals(write) != {key: marker}
                or len(write.raw["EmbeddedData"]) != 1
                or not compiler.supports_positioned_literal(write)
                or final.setdefault(key, marker) != marker
                or step.type not in ("block", "standard")
                or not block_arm_steps(
                    step, compiler.blocks, compiler.allocation_scope, nested=True
                )
            ):
                return False
            # The terminal write must run whenever this arm is selected.
            block = compiler.blocks[step.block_id]
            if any(
                e.raw.get("SkipLogic")
                or compiler.raw.get(e.question_id, {}).get("SkipLogic")
                for e in block.elements
            ):
                return False
            choices[key] = (replace(arm, children=children), [step])
            counts[key] += 1
        pool = frozenset(choices)
        # Independent allocators are valid only for identical or disjoint sets.
        if any(other != pool and other & pool for other in pools):
            return False
        pools.setdefault(pool, []).append(len(rounds))
        rounds.append(([], draw, choices))
    if any(len(indices) > len(pool) for pool, indices in pools.items()):
        return False
    folded = Counter()
    for field, n in compiler.writers.items():
        folded[field.casefold()] += n
    flags = {key.casefold() for key in counts}
    if len(flags) != len(counts) or any(
        folded[k.casefold()] != v for k, v in counts.items()
    ):
        return False
    # Postpone materializing the flags until after the shuffle only when
    # no respondent-facing step inside it can observe an intermediate value.
    if any(
        flags.intersection(k.casefold() for k in compiler.arm_field_references(step))
        for _, _, choices in rounds
        for _, (step,) in choices.values()
    ):
        return False

    start = len(compiler.assignments)
    _compile_rounds(compiler, outer, rounds, None, final)
    selected = defaultdict(list)
    for plan in compiler.assignments[start:]:
        if plan.get("kind") == "distinct_round":
            for alt in plan["alternatives"]:
                selected[alt["flag"]].append(
                    f"{plan['question']}.answer == {alt['alternative']!r}"
                )
    fields = {}
    start = len(compiler.items)
    for key, marker in final.items():
        name = make_name(f"qsf_{key}", outer.id, compiler.names)
        expression = (
            json.dumps(marker, ensure_ascii=False)
            + " if "
            + " or ".join(selected[key])
            + " else ''"
        )
        compiler.items.append(
            QuestionCompute(
                question_name=name,
                question_text="{{ " + expression + " }}",
                result_type="text",
            )
        )
        fields[key] = name
        compiler.fields[key] = name, {"", marker}
        compiler.guaranteed_field_domains[key] = {"", marker}
    compiler.positioned_fields.update(fields)
    compiler.field_windows.append((start, len(compiler.items) - 1))
    compiler.assignments.append(
        dict(kind="round_completion", flow_id=outer.id, fields=fields)
    )
    return True


def _compile_rounds(compiler, outer, rounds, keys, final=None, *, unreachable=()):
    exposures = {}
    # An outer shuffle can interleave independent, differently sized pools.
    # Round IDs stay stable across refreshes, regardless of visit order.
    groups = defaultdict(list)
    for index, (_, _, choices) in enumerate(rounds):
        groups[frozenset(choices)].append(index)
    bindings = {}
    for indices in groups.values():
        ordered = keys if keys is not None else list(rounds[indices[0]][2])
        ids = [str(i) for i, key in enumerate(ordered) if key not in unreachable]
        machine = make_name("qsf_rounds", outer.id, compiler.names)
        allocator = balanced_allocator(
            ids,
            rounds=[str(i) for i in indices],
            uniform_rounds=[
                str(i) for i in indices if not rounds[i][1].randomizer.evenly
            ],
        )
        states = SharedStateMap(SharedState(**{machine: allocator}))
        handle = getattr(states.by(compiler.allocation_scope), machine)
        for i in indices:
            bindings[i] = ordered, ids, machine, states, handle

    def visit(index):
        prefix, draw, choices = rounds[index]
        ordered, ids, machine, states, handle = bindings[index]
        for step in prefix:
            compiler.visit(step)
        name = make_name("qsf_assignment", draw.id, compiler.names)
        compiler.state_prefixes[name] = [
            handle.allocate(
                respondent_id=current.agent.respondent_id, round_id=str(index)
            ),
            handle.read(),
        ]
        view = f"shared_state.{machine}.alternatives['{index}']"
        compiler.items.append(
            QuestionCompute(
                question_name=name,
                question_text="{{ " + view + " }}",
                result_type="text",
            )
        )
        compiler.allocation_gates.append(
            (name, "{{ " + name + ".answer }} not in " + repr(ids))
        )
        # Topic identities follow the initial fields, independent of the
        # order in which each round's branches happen to be listed.
        arms, bodies = zip(*(choices[key] for key in ordered))
        alternatives = compiler.selected_blocks(
            replace(draw, children=arms), bodies, name, None, None
        )
        for key, arm, entry in zip(ordered, arms, alternatives):
            if final is not None:
                entry.update(
                    flag=key,
                    fields_flow_id=arm.children[-1].id,
                    values={key: final[key]},
                )
            else:
                block = compiler.blocks[arm.children[0].block_id]
                marker = next(
                    e.question_id for e in block.elements if e.kind == "question"
                )
                if key in unreachable:
                    entry.update(requires_displayed=marker, unreachable=True)
                    compiler.round_exposures[marker] = "False"
                    continue
                entry.update(unseen_questions=list(key), displayed_question=marker)
                test = "{{ " + name + ".answer }} == " + repr(entry["alternative"])
                exposures.setdefault(marker, []).append(test)
        compiler.assignments.append(
            dict(
                kind="distinct_round" if final is not None else "display_round",
                flow_id=draw.id,
                round_id=str(index),
                evenly=draw.randomizer.evenly,
                order_flow_id=outer.id,
                question=name,
                state_id=states.state_id,
                machine=machine,
                scope=compiler.allocation_scope,
                respondent_id_field="respondent_id",
                initial_counts="zero",
                count_basis="allocation_at_randomizer_entry",
                alternatives=alternatives,
            )
        )

    compiler.shuffle_flow_blocks(outer, None, visit_round=visit)
    for qid, tests in exposures.items():
        compiler.round_exposures[qid] = " or ".join(f"({test})" for test in tests)
