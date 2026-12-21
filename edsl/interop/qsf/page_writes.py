"""Literal values written after pages in a full, possibly gated permutation."""

from dataclasses import dataclass, replace
import json

from ...questions import QuestionCompute
from .group_conditions import _has_jump
from .questions import make_name
from .randomization import block_arm_steps, distinct_draw_visits
from .treatment import literal_field_row


@dataclass
class PageWrites:
    conditions: list
    pages: list
    values: list
    sources: list


def page_writes(compiler, node):
    """Require stable inputs and no reads of a sibling's pending writes."""
    if (
        not compiler.literal_writes or not compiler.plain_draw(node)
        or node.randomizer.evenly is None or len(node.children) < 2
        or node.randomizer.present != len(node.children)
        or not distinct_draw_visits(node)
        or any(
            c.type not in ("branch", "group") or len(c.children) < 2
            or c.children[-1].type != "embedded_data"
            for c in node.children
        )
    ):
        return None
    if any(c.type == "branch" for c in node.children):
        gated = compiler.conditional_draw_arms(node)
        if not gated:
            return None
        groups, conditions = gated
    else:
        groups, conditions = node, ["True"] * len(node.children)
    pages, rows, sources = [], [], []
    ids = {node.id}
    for group in groups.children:
        if group.raw.keys() - {"Type", "FlowID", "Flow", "Description"}:
            return None
        *body, write = group.children
        if (
            not isinstance(write.raw.get("EmbeddedData"), list)
            or not all(isinstance(f, dict) for f in write.raw["EmbeddedData"])
            or not compiler.supports_positioned_literal(write)
            or any(
                step.type not in ("block", "standard")
                or not block_arm_steps(step, compiler.blocks, compiler.allocation_scope, nested=True)
                or _has_jump(compiler, step)
                for step in body
            )
        ):
            return None
        for step in (group, *group.children):
            if not step.id or step.id in ids:
                return None
            ids.add(step.id)
        try:
            values = literal_field_row(write, scenario_rows=False)
        except ValueError:
            return None
        if not values or any(
            k.startswith("Q_") or "{" in v or "}" in v for k, v in values.items()
        ):
            return None
        rows.append(values)
        pages.append(replace(group, children=body))
        sources.append(write.id)
    outputs = {key.casefold() for row in rows for key in row}
    if any(k.casefold() in outputs for k in compiler.arm_field_references(node)):
        return None
    return PageWrites(conditions, pages, rows, sources)


def emit_page_writes(compiler, node, guard, plan):
    """Use the saved block order for both page presentation and last-write wins."""
    pool, _ = compiler.eligible_pool(node, plan.conditions, guard)
    name = pool.question_name

    def visit(index):
        skip = f"'{index}' not in ({{{{ {name}.answer if {name} else [] }}}} or [])"
        compiler.visit(plan.pages[index], skip, arm_guard=skip)

    compiler.shuffle_flow_blocks(node, guard, visit_round=visit)
    if not compiler.order_plans or compiler.order_plans[-1]["flow_id"] != node.id:
        return  # The shuffle itself already recorded its review finding.
    order = compiler.order_plans[-1]
    labels = list(order["blocks"])
    fields = {}
    start = len(compiler.items)
    for field in dict.fromkeys(k for row in plan.values for k in row):
        previous, domain = compiler.fields.get(field, (None, {""}))
        fallback = previous + ".answer" if previous else "''"
        # Positions are one-based. An inactive or sparse arm contributes
        # nothing, so position zero forwards the incoming value when needed.
        candidates = [f"[(0, {fallback})]"]
        domain = set(domain)
        for i, (block, row) in enumerate(zip(labels, plan.values)):
            if field not in row:
                continue
            domain.add(row[field])
            position = f"run.block_positions[{order['name']!r}][{block!r}]"
            value = json.dumps(row[field], ensure_ascii=False)
            candidates.append(
                # A skipped compute can expose an unbound AnswerRef in
                # model runs, while a submitted pool always holds a list.
                f"([({position}, {value})] if {name} and {name}.answer is sequence "
                f"and '{i}' in {name}.answer else [])"
            )
        question = make_name(f"qsf_{field}", node.id, compiler.names)
        compiler.items.append(QuestionCompute(
            question_name=question, result_type="text",
            question_text="{{ (" + " + ".join(candidates) + ") | max | last }}",
        ))
        compiler.fields[field] = question, domain
        compiler.guaranteed_field_domains[field] = domain
        fields[field] = question
    compiler.positioned_fields.update(fields)
    compiler.field_windows.append((start, len(compiler.items) - 1))
    compiler.assignments.append(dict(
        kind="shuffled_page_writes", flow_id=node.id, order=order["name"],
        pool=name, fields=fields, eligibility=guard,
        arms=[
            dict(flow_id=group.id, block=label, fields_flow_id=source, values=row)
            for group, label, source, row in zip(plan.pages, labels, plan.sources, plan.values)
        ],
    ))
