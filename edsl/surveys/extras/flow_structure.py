"""Read-only presentation helpers for survey groups and state operations."""

import json

from edsl.sharedstate.refs import AnswerRef, ContextRef


def reference_label(value):
    if isinstance(value, AnswerRef):
        return value.question_name + ".answer"
    if isinstance(value, ContextRef):
        return ".".join(value.path)
    if isinstance(value, dict):
        return (
            "{"
            + ", ".join(f"{k}: {reference_label(v)}" for k, v in value.items())
            + "}"
        )
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(reference_label(v) for v in value) + "]"
    return json.dumps(value, ensure_ascii=False)


def add_containers(graph, survey):
    """Nest compatible page, block, and order regions without duplicating questions.

    Sampling pools and crossing regions are associations, not containment.
    """
    names = survey.question_names
    blocks = survey.question_order["blocks"]
    by_name = {b["name"]: b for b in blocks}
    regions = []
    order_ids, block_ids = {}, {}
    for i, order in enumerate(survey.question_order.get("block_order", [])):
        members = {q for b in order["blocks"] for q in by_name[b]["questions"]}
        allowed = order["allowed_orders"]
        label = f"Block order: {order['name']}"
        label += (
            "\nAll permutations"
            if allowed is None
            else f"\n{len(allowed)} allowed orders"
        )
        if "sample_size" in order:
            label += f"\nChoose {order['sample_size']} of {len(order['blocks'])} blocks"
        regions.append(
            dict(
                id=f"order_{i}",
                label=label,
                members=members,
                role=0,
                color="lightyellow",
            )
        )
        order_ids[order["name"]] = f"order_{i}"
    for i, block in enumerate(blocks):
        label = f"Block: {block['name']}\n" + (
            "Shuffle questions"
            if block["method"] == "permute"
            else "Keep internal order"
        )
        regions.append(
            dict(
                id=f"block_{i}",
                label=label,
                members=set(block["questions"]),
                role=1,
                color="lightblue",
            )
        )
        block_ids[block["name"]] = f"block_{i}"
    for i, (name, (start, end)) in enumerate(survey.question_groups.items()):
        regions.append(
            dict(
                id=f"page_{i}",
                label=f"Page group: {name}",
                members=set(names[start : end + 1]),
                role=2,
                color="honeydew",
            )
        )
    regions.sort(key=lambda r: (-len(r["members"]), r["role"]))
    accepted = []
    memberships = {}
    for region in regions:
        members = region["members"]
        crossing = any(
            members & r["members"]
            and not (members <= r["members"] or r["members"] <= members)
            for r in accepted
        )
        if crossing:
            graph.add_node(
                region["id"],
                label=region["label"] + "\n(overlapping membership)",
                fill_color=region["color"],
            )
            for q in names:
                if q in members:
                    graph.add_edge(
                        region["id"],
                        f"Q{names.index(q)}",
                        label="member",
                        style="dotted",
                    )
            continue
        parents = [r for r in accepted if members <= r["members"]]
        parent = "cluster_" + parents[-1]["id"] if parents else None
        cluster = "cluster_" + region["id"]
        graph.add_subgraph(
            cluster, label=region["label"], fill_color=region["color"], parent=parent
        )
        # Header nodes are stable targets for policy links to blocks/clusters.
        if region["role"] != 2:
            graph.add_node(
                region["id"],
                label=region["label"],
                fill_color="white",
                subgraph=cluster,
            )
        accepted.append(region)
        for name in members:
            memberships[name] = cluster
    for order in survey.question_order.get("block_order", []):
        for block in order["blocks"]:
            graph.add_edge(
                order_ids[order["name"]],
                block_ids[block],
                label="moves as a unit",
                style="dotted",
                color="orange",
            )
    return memberships, block_ids


class StateNodes:
    """Represent definitions and anchored steps without resolving or executing them."""

    def __init__(self, graph, question_ids):
        self.graph = graph
        self.question_ids = question_ids
        self.machines = {}
        self.count = 0

    def add(self, step, phase, subgraph=None):
        key = (step.state_id, step.target, reference_label(step.scope))
        machine = step.definition.machines[step.target]
        if key not in self.machines:
            if not self.machines:
                self.graph.add_subgraph(
                    "shared_state",
                    label="Shared state · definitions, not live values",
                    fill_color="lavender",
                )
            node = f"Machine{len(self.machines)}"
            self.machines[key] = node
            label = (
                f"Machine: {machine.name}\nBinding: {step.target}\n"
                f"State ID: {step.state_id}\nScope: {reference_label(step.scope)}\n"
                f"Fields: {', '.join(machine.fields) or '(none)'}\n"
                f"Commands: {', '.join(machine.commands) or '(none)'}\n"
                f"View: {', '.join(machine.view) or '(none)'}"
            )
            self.graph.add_node(
                node,
                label=label,
                shape="box",
                fill_color="white",
                subgraph="shared_state",
            )
        machine_id = self.machines[key]
        node = f"StateStep{self.count}"
        self.count += 1
        command = getattr(step, "command", None)
        label = f"{phase}: {step.target}." + (command if command else "read")
        if command:
            for name, value in step.inputs.items():
                label += f"\n{name} ← {reference_label(value)}"
        self.graph.add_node(
            node, label=label, shape="hexagon", fill_color="lavender", subgraph=subgraph
        )
        if command:
            self.graph.add_edge(
                node,
                machine_id,
                label="atomic write",
                style="dashed",
                color="purple",
                constraint=False,
            )
        else:
            self.graph.add_edge(
                machine_id,
                node,
                label="read view",
                style="dashed",
                color="purple",
                constraint=False,
            )
        for ref in step.answer_refs:
            if ref.question_name in self.question_ids:
                self.graph.add_edge(
                    self.question_ids[ref.question_name],
                    node,
                    label=ref.question_name + ".answer",
                    style="dashed",
                    color="purple",
                    constraint=False,
                )
        return node
