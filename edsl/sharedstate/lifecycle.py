"""Mermaid lifecycle diagrams for explored graphs and individual replays."""

import json
import re

from .exploration import state_key


def _label(text):
    # Mermaid entity codes keep quotes, markup, and diagram syntax in labels.
    return re.sub(r"[^\w ./=,+()-]", lambda m: f"#{ord(m[0])};", text)


def _projection(state, paths):
    if not paths:
        return state_key(state)
    parts = []
    for path, keys in paths:
        value = state
        for key in keys:
            if isinstance(value, dict) and key in value:
                value = value[key]
            elif (
                isinstance(value, list)
                and re.fullmatch(r"0|[1-9][0-9]*", key)
                and int(key) < len(value)
            ):
                value = value[int(key)]
            else:
                parts.append(f"{path} = (missing)")
                break
        else:
            parts.append(f"{path} = {state_key(value)}")
    return ", ".join(parts)


def lifecycle_diagram(report, *, project=()):
    """Render an explore_machine report, optionally grouping by JSON pointers."""
    paths = []
    for path in project:
        if not path.startswith("/") or re.search(r"~(?![01])", path):
            raise ValueError(f"Expected a JSON pointer starting with '/': {path!r}")
        keys = [
            key.replace("~1", "/").replace("~0", "~") for key in path[1:].split("/")
        ]
        if keys[0] not in report["states"][0]["state"]:
            raise ValueError(f"Unknown state field in projection {path!r}")
        paths.append((path, keys))

    captions = {
        "trace": "One replayed trace",
        "truncated": "Partial exploration of supplied cases",
        "exhausted": "Exhaustive for supplied cases",
        "execution_error": "Exploration with execution errors",
    }
    lines = ["stateDiagram-v2"]
    labels = {}
    nodes = []
    shows_close = any(case.get("operation") == "close" for case in report["cases"])
    for node in report["states"]:
        label = _projection(node["state"], paths)
        if shows_close:
            label += " (closed)" if node.get("closed") else " (open)"
        if label not in labels:
            node_id = f"S{len(labels)}"
            labels[label] = node_id
            lines.append(f'    state "{_label(label)}" as {node_id}')
        nodes.append(labels[label])
    lines.extend(
        ["    [*] --> S0", f'    note right of S0 : {captions[report["coverage"]]}']
    )
    # Mermaid state diagrams can collapse parallel edges and display just the
    # last label. Keep every distinct call visible on the shared arrow.
    arrows = {}
    for edge in report["edges"]:
        case = report["cases"][edge["case"]]
        label = "$close" if case.get("operation") == "close" else case["command"]
        for key in ("inputs", "current"):
            if case.get(key):
                label += f" {key}={json.dumps(case[key], ensure_ascii=False)}"
        if edge["status"] != "applied":
            label += f' ({edge["status"]})'
        pair = nodes[edge["source"]], nodes[edge["target"]]
        arrows.setdefault(pair, {})[_label(label)] = None
    for (source, target), calls in arrows.items():
        lines.append(f"    {source} --> {target} : {'<br/>'.join(calls)}")
    return "\n".join(lines) + "\n"


def replay_diagram(initial, cases, steps, *, project=()):
    """Draw just the transitions executed by state simulate."""
    return lifecycle_diagram(
        {
            "coverage": "trace",
            "states": [{"state": initial}, *steps],
            "cases": cases,
            "edges": [
                {
                    "source": i,
                    "target": i + 1,
                    "case": i,
                    "status": step["event"]["status"],
                }
                for i, step in enumerate(steps)
            ],
        },
        project=project,
    )
