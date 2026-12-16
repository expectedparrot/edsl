"""Independent balanced treatments inside a permutation of gated page groups."""

from dataclasses import dataclass, replace

from .group_conditions import _has_jump
from .randomization import block_arm_steps, distinct_draw_visits
from .treatment import exclude_when, random_integer_fields, treatment_rows, writer_counts
from .treatment_prompts import treatment_prompts


@dataclass
class Section:
    prefix: list
    draw: object
    rows: list
    prompts: dict
    integers: dict
    pages: list
    keys: set


def _integers(step, writers):
    values = random_integer_fields(step, writers)
    if not values or not values[0] or values[1] or values[2]:
        raise ValueError("expected independent integer draws")
    return values


def _section(compiler, group, outputs):
    if group.type != "group" or group.raw.keys() - {"Type", "FlowID", "Flow", "Description"}:
        return None
    counts = writer_counts(group)
    local = {key.casefold() for key in counts}
    reads = {key.casefold() for key in compiler.arm_field_references(group, live_text=True)}
    if (
        not local or reads & (outputs - local) or len(local) != len(counts)
        or any(
            compiler.writer_spellings[key.casefold()] != count
            or key in compiler.fields or key.startswith("Q_")
            for key, count in counts.items()
        )
    ):
        return None
    prefix = []
    steps = iter(group.children)
    for draw in steps:
        if draw.type != "embedded_data":
            break
        prefix.append((draw, _integers(draw, compiler.writers)))
    else:
        return None
    pages = list(steps)
    if (
        draw.type != "randomizer" or not compiler.plain_draw(draw)
        or draw.randomizer.evenly is not True or draw.randomizer.present != 1
        or not pages or any(
            p.type not in ("block", "standard")
            or not block_arm_steps(p, compiler.blocks, compiler.allocation_scope, nested=True)
            or _has_jump(compiler, p)
            or (compiler.blocks[p.block_id].raw.get("Options") or {}).get("Looping")
            not in (None, False, "false")
            for p in pages
        )
    ):
        return None
    # Keep literal alternatives on the normal allocation path. Only the
    # selected alternative may generate its additional random numbers.
    arms, integers = [], {}
    for i, arm in enumerate(draw.children):
        fields = arm.raw.get("EmbeddedData")
        if (
            arm.type != "embedded_data" or arm.children or not isinstance(fields, list)
            or not all(isinstance(f, dict) for f in fields)
            or not compiler.supports_positioned_literal(arm)
        ):
            return None
        numbers, literals = [], []
        for field in fields:
            target = numbers if str(field.get("Value")).startswith("${rand://") else literals
            target.append(field)
        if numbers:
            step = replace(arm, raw={**arm.raw, "EmbeddedData": numbers})
            integers[i] = _integers(step, compiler.writers)
        arms.append(replace(arm, raw={**arm.raw, "EmbeddedData": literals}))
    draw = replace(draw, children=arms)
    try:
        rows = treatment_rows(draw, compiler.writers, target="balanced")
        prompts = {}
    except ValueError:
        rows, prompts = treatment_prompts(compiler, draw, compiler.writers)
    return Section(prefix, draw, rows, prompts, integers, pages, set(counts))


def shuffled_treatments(compiler, node, guard):
    """Validate every section before creating the first shared-state operation."""
    if (
        not compiler.literal_writes or not compiler.closed_inventory or not compiler.allocation_scope
        or not compiler.plain_draw(node) or len(node.children) < 2
        or node.randomizer.present != len(node.children) or node.randomizer.evenly is None
        or not all(
            c.type in ("branch", "group") and any(s.type == "randomizer" for s in c.children)
            for c in node.children
        )
        or not distinct_draw_visits(node)
    ):
        return False
    ids = set()
    pending = [node]
    while pending:
        step = pending.pop()
        if not step.id or step.id in ids:
            return False
        ids.add(step.id)
        pending.extend(step.children)
    groups, conditions = node, ["True"] * len(node.children)
    if any(c.type == "branch" for c in node.children):
        gated = compiler.conditional_draw_arms(node)
        if not gated:
            return False
        groups, conditions = gated
    outputs = {key.casefold() for key in writer_counts(node)}
    plans = []
    for child, group in zip(node.children, groups.children):
        gate = replace(child, children=[], raw={"BranchLogic": child.branch_logic})
        if any(k.casefold() in outputs for k in compiler.arm_field_references(gate)):
            return False
        try:
            plan = _section(compiler, group, outputs)
        except ValueError:
            return False
        if not plan:
            return False
        plans.append(plan)

    def visit(index):
        plan = plans[index]
        condition = conditions[index]
        skip = guard if condition == "True" else exclude_when(guard, f"not ({condition})")
        for step, values in plan.prefix:
            compiler.bind_random_integer_fields(step, values, guard=skip)
            if skip:
                compiler.optional_numeric_fields.update(values[0])
        compiler.balanced_fields(plan.draw, plan.rows, skip, prompt_bank=plan.prompts)
        audit = compiler.assignments[-1]
        audit.update(shuffled_in=node.id, section_flow_id=node.children[index].id)
        draw = audit["question"]
        for i, values in plan.integers.items():
            test = "{{ " + draw + ".answer if " + draw + " else 'None' }} != " + repr(str(i))
            compiler.bind_random_integer_fields(
                plan.draw.children[i], values, guard=exclude_when(skip, test)
            )
            compiler.optional_numeric_fields.update(values[0])
            audit["alternatives"][i]["integer_fields"] = {
                key: compiler.numeric_fields[key] for key in values[0]
            }
        for page in plan.pages:
            compiler.visit(page, skip, arm_guard=skip)
        # Only these pages have a proven read after the corresponding write.
        for key in plan.keys:
            for mapping in (
                compiler.fields, compiler.guaranteed_field_domains, compiler.stimulus_fields,
                compiler.positioned_fields, compiler.numeric_fields,
            ):
                mapping.pop(key, None)
            compiler.optional_numeric_fields.discard(key)

    compiler.shuffle_flow_blocks(node, guard, visit_round=visit)
    if compiler.order_plans and compiler.order_plans[-1]["flow_id"] == node.id:
        order = compiler.order_plans[-1]
        order["treatment_sections"] = {
            plan.draw.id: label for plan, label in zip(plans, order["blocks"], strict=True)
        }
    return True
