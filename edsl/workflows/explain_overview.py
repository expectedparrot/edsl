"""Structural overview of long workflow chains, with no game-name inference."""

from collections import Counter
from html import escape
import textwrap


def chain_groups(steps):
    """Partition into single-entry, single-exit chains with identical assignees.

    Only declared dependency edges determine chains. Conditions and state effects
    are not interpreted, and membership does not imply identical steps or rounds.
    """
    by_name = {s["name"]: s for s in steps}
    parents = {s["name"]: set(s["after"] + s["settled_after"]) for s in steps}
    children = {name: set() for name in by_name}
    for child, names in parents.items():
        for name in names:
            children[name].add(child)
    previous, following = {}, {}
    for name, row in by_name.items():
        if len(parents[name]) != 1:
            continue
        parent = next(iter(parents[name]))
        if (
            children[parent] == {name}
            and len(parents[parent]) <= 1
            and len(children[name]) <= 1
            and row["assigned"] == by_name[parent]["assigned"]
        ):
            previous[name] = parent
            following[parent] = name
    groups, seen = [], set()
    for step in steps:
        name = step["name"]
        if name in seen:
            continue
        while name in previous:
            name = previous[name]
        members = [name]
        while name in following:
            name = following[name]
            members.append(name)
        seen.update(members)
        groups.append(members)
    owner = {name: i for i, group in enumerate(groups) for name in group}
    edges = sorted(
        {
            (owner[parent], owner[s["name"]], kind)
            for s in steps
            for kind in ("after", "settled_after")
            for parent in s[kind]
            if owner[parent] != owner[s["name"]]
        }
    )
    return groups, edges


def render_overview(steps):
    """Return a compact overview only when chain contraction is substantial."""
    if len(steps) < 40:
        return ""
    groups, edges = chain_groups(steps)
    if len(groups) < 3 or len(groups) > len(steps) * 2 / 3:
        return ""
    from .explain import question_summary

    by_name = {s["name"]: s for s in steps}
    indices = {s["name"]: i for i, s in enumerate(steps)}
    lanes = list(dict.fromkeys(tuple(by_name[g[0]]["assigned"]) for g in groups))
    ranks = {}
    remaining = set(range(len(groups)))
    while remaining:
        ready = [
            i
            for i in sorted(remaining)
            if all(a in ranks for a, b, _ in edges if b == i)
        ]
        if not ready:
            raise ValueError("Dependency cycle in workflow overview")
        for i in ready:
            ranks[i] = max((ranks[a] + 1 for a, b, _ in edges if b == i), default=0)
            remaining.remove(i)
    lane_width, node_height, gap = 206, 96, 32
    header = 64
    positions = {}
    top = header
    for rank in range(max(ranks.values()) + 1):
        occupied = Counter()
        for i, group in enumerate(groups):
            if ranks[i] != rank:
                continue
            lane = lanes.index(tuple(by_name[group[0]]["assigned"]))
            positions[i] = (
                lane * lane_width + 12,
                top + occupied[lane] * (node_height + gap),
            )
            occupied[lane] += 1
        top += max(occupied.values(), default=1) * (node_height + gap)
    width = max(1, len(lanes)) * lane_width
    parts = [
        f'<div class="overview-scroll" tabindex="0" role="region" aria-label="Workflow overview; scroll horizontally to see all assignments"><svg class="chain-overview" width="{width}" height="{top}" viewBox="0 0 {width} {top}" role="img" aria-label="Dependency overview with serial chains folded">',
        '<defs><marker id="overview-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto"><path d="M0 0 L10 5 L0 10" fill="#52616b"/></marker></defs>',
    ]

    def label(x, y, lines, cls):
        return (
            f'<text x="{x}" y="{y}" class="{cls}">'
            + "".join(
                f'<tspan x="{x}" dy="{0 if n == 0 else 14}">{escape(line)}</tspan>'
                for n, line in enumerate(lines)
            )
            + "</text>"
        )

    for lane, names in enumerate(lanes):
        full = ", ".join(names) or "Unassigned"
        lines = textwrap.wrap(full, width=28)
        parts.append(
            "<g><title>"
            + escape(full)
            + "</title>"
            + label(
                lane * lane_width + 20,
                17,
                lines[:2] + (["…"] if len(lines) > 2 else []),
                "lane-label",
            )
            + "</g>"
        )
    for source, target, kind in edges:
        sx, sy = positions[source]
        tx, ty = positions[target]
        sx += (lane_width - 24) / 2
        tx += (lane_width - 24) / 2
        sy += node_height
        middle = (sy + ty) / 2
        parts.append(
            f'<path class="overview-edge {kind}" data-from="chain-{source}" data-to="chain-{target}" d="M {sx} {sy} C {sx} {middle}, {tx} {middle}, {tx} {ty}" marker-end="url(#overview-arrow)"><title>{escape(groups[source][-1])} → {escape(groups[target][0])} ({kind})</title></path>'
        )
    for i, group in enumerate(groups):
        x, y = positions[i]
        first, last = indices[group[0]] + 1, indices[group[-1]] + 1
        heading = (
            f"{len(group)} steps · {first} → {last}"
            if len(group) > 1
            else f"Step {first}"
        )
        names = [group[0], "→ " + group[-1]] if len(group) > 1 else [group[0]]
        name_lines = [
            (
                textwrap.shorten(n, width=29, placeholder="…")
                if " " in n
                else (n[:27] + "…" if len(n) > 29 else n)
            )
            for n in names
        ]
        conditions = sum(by_name[name]["condition"] is not None for name in group)
        writes = sum(bool(by_name[name]["writes"]) for name in group)
        counts = f"{conditions} conditional · {writes} write state"
        responses = list(
            dict.fromkeys(question_summary(by_name[name]) for name in group)
        )
        response = (
            responses[0]
            if len(responses) == 1
            else f"{len(responses)} response formats"
        )
        short_response = response if len(response) <= 29 else response[:27] + "…"
        tooltip = " → ".join(group) + "\nResponse: " + " / ".join(responses)
        parts.append(
            f'<a class="chain-link" href="#chain-{i}" data-chain="chain-{i}" aria-label="Inspect {escape(heading)}"><title>{escape(tooltip)}</title><rect class="node" x="{x}" y="{y}" width="{lane_width-24}" height="{node_height}"/>'
            + label(x + 8, y + 17, [heading], "lane-label")
            + label(x + 8, y + 36, name_lines, "node-label")
            + label(x + 8, y + 66, [short_response], "node-label")
            + label(x + 8, y + 85, [counts], "row-number")
            + "</a>"
        )
    parts.append("</svg></div>")
    # These panels are copied into the shared inspector; every member remains a
    # normal step link. Do not embed raw JSON in executable script content.
    for i, group in enumerate(groups):
        members = []
        for name in group:
            step = by_name[name]
            flags = []
            if step["condition"] is not None:
                flags.append("conditional")
            if step["writes"]:
                flags.append("writes state")
            members.append(
                f'<li><a class="chain-step-link" data-step="step-{indices[name]}" href="#step-{indices[name]}">{indices[name]+1}. {escape(name)}</a>'
                + (
                    ' <span class="muted">' + ", ".join(flags) + "</span>"
                    if flags
                    else ""
                )
                + "</li>"
            )
        responses = list(
            dict.fromkeys(question_summary(by_name[name]) for name in group)
        )
        parts.append(
            f'<template id="chain-{i}" data-title="{len(group)} step'
            + ("s" if len(group) > 1 else "")
            + '"><p>Assigned: '
            + escape(", ".join(by_name[group[0]]["assigned"]) or "None")
            + "</p><p>Responses: "
            + escape(" / ".join(responses))
            + '</p><p>Dependency order within this chain. Conditions and effects can differ; select a step for its full rules.</p><ol class="chain-members">'
            + "".join(members)
            + "</ol></template>"
        )
    return "".join(parts)
