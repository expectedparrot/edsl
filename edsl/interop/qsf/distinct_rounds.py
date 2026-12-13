"""Translate shuffled rounds that retire one eligible topic per visit."""

from collections import Counter
from dataclasses import replace

from ...questions import QuestionCompute
from ...sharedstate import SharedState, SharedStateMap, balanced_allocator, current
from .logic import boolean_expression
from .questions import make_name
from .randomization import block_arm_steps
from .treatment import initial_literals


def _flag(test):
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
        or test.get("Operator") != "EqualTo"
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
    keys = list(initial)
    ids = [str(i) for i in range(len(keys))]
    machine = make_name("qsf_rounds", outer.id, compiler.names)
    uniform = [
        ids[i] for i, (_, draw, _) in enumerate(rounds) if not draw.randomizer.evenly
    ]
    allocator = balanced_allocator(ids, rounds=ids, uniform_rounds=uniform)
    states = SharedStateMap(SharedState(**{machine: allocator}))
    handle = getattr(states.by(compiler.allocation_scope), machine)

    def visit(index):
        prefix, draw, choices = rounds[index]
        for step in prefix:
            compiler.visit(step)
        name = make_name("qsf_assignment", draw.id, compiler.names)
        compiler.state_prefixes[name] = [
            handle.allocate(
                respondent_id=current.agent.respondent_id, round_id=ids[index]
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
        arms, bodies = zip(*(choices[key] for key in keys))
        alternatives = compiler.selected_blocks(
            replace(draw, children=arms), bodies, name, None, None
        )
        for key, arm, entry in zip(keys, arms, alternatives):
            entry.update(
                flag=key, fields_flow_id=arm.children[-1].id, values={key: final[key]}
            )
        compiler.assignments.append(
            dict(
                kind="distinct_round",
                flow_id=draw.id,
                round_id=ids[index],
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
    # No page inside the shuffle reads a flag. On reaching the end of a
    # complete permutation each flag has exactly one authored write.
    compiler.bind_positioned_literals(replace(defaults, id=outer.id), final)
    compiler.assignments[-1]["kind"] = "round_completion"
    return True
