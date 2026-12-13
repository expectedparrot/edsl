"""Offline, deterministic documentation of any portable workflow experiment."""

from html import escape
import json
import textwrap
from os.path import commonprefix

from edsl._data_contracts import definition_fingerprint
from .visibility import template_references, OWN, DYNAMIC


def text(value):
    return escape(str(value), quote=True)


def literal(value):
    return "<pre>" + text(json.dumps(value, indent=2, ensure_ascii=False)) + "</pre>"


def detail(label, value):
    return (
        '<details class="source"><summary>'
        + text(label)
        + "</summary>"
        + literal(value)
        + "</details>"
    )


def state_operation(op):
    location = (
        str(op.get("state_id", "?"))
        + " / "
        + str(op.get("scope", "?"))
        + " / "
        + str(op.get("target", "?"))
    )
    if op.get("kind") == "read":
        parameters = op.get("view_parameters", {})
        return (
            "Read the declared view of "
            + location
            + "."
            + (
                " View parameters: " + json.dumps(parameters, ensure_ascii=False)
                if parameters
                else ""
            )
        )
    return (
        "Apply command "
        + str(op.get("command", "?"))
        + " to "
        + location
        + ". Inputs: "
        + json.dumps(op.get("inputs", {}), ensure_ascii=False)
    )


def reference(path):
    if (
        len(path) >= 4
        and path[:2] == ("workflow", "answers")
        and all(isinstance(p, str) for p in path[2:4])
    ):
        return 'Answer "' + path[3] + '" from step "' + path[2] + '"'
    return " → ".join(
        (
            "participant.name"
            if p is OWN
            else "[dynamic lookup]" if p is DYNAMIC else str(p)
        )
        for p in path
    )


def explain_data(experiment):
    """Resolve declarative assignments, retaining unknown semantics as source data."""
    workflow = experiment.workflow
    serialized = experiment.to_dict()
    # Portable steps refer to shared definitions once. Runtime step.to_dict()
    # expands every read/write definition and can inflate a report by 100x.
    sources = {s["name"]: s for s in serialized["workflow"]["steps"]}
    participants = []
    for agent in experiment.agents:
        executor = experiment.execution_plan.resolve(agent.traits)
        participants.append(
            {
                "name": agent.name,
                "traits": dict(agent.traits),
                "instruction": agent.instruction,
                "executor": executor.to_dict(),
            }
        )
    steps = []
    for step in workflow.steps:
        source = sources[step.name]
        survey = step.survey.to_dict()
        paths = list(template_references(survey))
        refs = sorted({reference(r) for r in paths})
        steps.append(
            {
                "name": step.name,
                "assigned": [
                    a.name for a in experiment.agents if step.assignee.matches(a.traits)
                ],
                "output_access": [
                    a.name
                    for a in experiment.agents
                    if step.output_visibility is None
                    or any(s.matches(a.traits) for s in step.output_visibility)
                ],
                "after": list(step.after),
                "settled_after": list(step.settled_after),
                "completion": step.completion.to_dict(),
                "condition": (
                    step.enabled_when.to_dict()
                    if step.enabled_when is not None
                    else None
                ),
                "answer_bounds": {
                    question: [
                        bound.to_dict() if bound is not None else None for bound in pair
                    ]
                    for question, pair in step.answer_bounds.items()
                },
                "questions": survey["questions"],
                "references": refs,
                "answer_inputs": sorted(
                    {
                        (r[2], r[3])
                        for r in paths
                        if len(r) >= 4
                        and r[:2] == ("workflow", "answers")
                        and all(isinstance(v, str) for v in r[2:4])
                    }
                ),
                "value_inputs": sorted(
                    {
                        str(r[2]) + "." + str(r[3])
                        for r in paths
                        if len(r) >= 4
                        and r[:2] == ("workflow", "derived")
                        and all(isinstance(v, str) for v in r[2:4])
                    }
                ),
                "history": [h.to_dict() for h in step.participant_history],
                "history_recipients": {
                    h.source_step: [
                        a.name
                        for a in experiment.agents
                        if step.assignee.matches(a.traits)
                        and workflow.step(h.source_step).assignee.matches(a.traits)
                    ]
                    for h in step.participant_history
                },
                "reads": source["reads"],
                "writes": source["writes"],
                "metadata": dict(step.metadata),
                "source": source,
            }
        )
    return {
        "name": workflow.name,
        "fingerprint": definition_fingerprint(serialized),
        "participants": participants,
        "steps": steps,
        "derived": [d.to_dict() for d in workflow.derived_values],
        "states": [s.to_dict() for s in experiment.states],
        "state_definitions": serialized["workflow"].get("state_definitions", {}),
        "repeats": [r.to_dict() for r in workflow.repeat_blocks],
        "pause_rules": [r.to_dict() for r in workflow.pause_rules],
        "metadata": experiment.metadata,
    }


def compact(value):
    """Lossless, deterministic notation; unknown expressions remain literal."""
    if isinstance(value, dict):
        op, args, kw = value.get("op"), value.get("args", []), value.get("kwargs", {})
        if (
            op == "ref"
            and not args
            and set(kw) == {"namespace", "name"}
            and set(value) <= {"op", "args", "kwargs"}
        ):
            return str(kw["namespace"]) + "." + str(kw["name"])
        if op and set(value) <= {"op", "args", "kwargs"}:
            return (
                str(op)
                + "("
                + ", ".join(
                    [compact(a) for a in args]
                    + [str(k) + "=" + compact(v) for k, v in kw.items()]
                )
                + ")"
            )
    return json.dumps(value, ensure_ascii=False, separators=(", ", ": "))


def condition_text(condition, indices):
    if condition is None:
        return "—"
    state_condition = condition
    state_status = "complete"
    if (
        condition.get("type") == "not"
        and condition.get("condition", {}).get("type") == "machine_complete"
    ):
        state_condition = condition["condition"]
        state_status = "open"
    if state_condition.get("type") == "machine_complete":
        source = state_condition["state_condition"]
        return f"{state_status}({source['state_id']}[{compact(source['scope'])}].{source['target']})"
    if condition.get("type") == "expression":
        from .definition import WorkflowExpression

        expression = WorkflowExpression.from_dict(condition["expression"])
        # Use the diagram's numbered source for a simple answer comparison.
        # Retain the ordinary formatter for any more complex expression.
        if (
            expression.op == "equals"
            and not expression.options
            and len(expression.args) == 2
        ):
            for answer, value in (expression.args, tuple(reversed(expression.args))):
                if (
                    isinstance(answer, WorkflowExpression)
                    and answer.op == "step_answer"
                    and not answer.args
                    and set(answer.options) == {"step_name", "question_name"}
                    and isinstance(value, WorkflowExpression)
                    and value.op == "literal"
                    and not value.options
                ):
                    return condition_text(
                        {
                            "type": "answer_equals",
                            **answer.options,
                            "equals": value.args[0],
                        },
                        indices,
                    )
        return expression_text(condition["expression"])
    if condition.get("type") in {"all", "any"}:
        children = condition.get("conditions", [])
        if not children:
            return "always" if condition["type"] == "all" else "never"
        joiner = " and " if condition["type"] == "all" else " or "
        return "(" + joiner.join(condition_text(c, indices) for c in children) + ")"
    if condition.get("type") == "not":
        return "not (" + condition_text(condition["condition"], indices) + ")"
    if condition.get("type") == "step_completed":
        source = condition.get("step_name", "?")
        source = str(indices[source] + 1).zfill(2) if source in indices else source
        return "completed(" + source + ")"
    if condition.get("type") == "answer_equals":
        source = condition.get("step_name", "?")
        source = str(indices[source] + 1).zfill(2) if source in indices else source
        return (
            source
            + "."
            + str(condition.get("question_name", "?"))
            + " = "
            + compact(condition.get("equals"))
        )
    return compact(condition)


def expression_text(value):
    from .definition import WorkflowExpression
    from .expression_syntax import format_expression

    return format_expression(WorkflowExpression.from_dict(value))


def bounds_text(question, pair):
    low, high = pair
    if low is None and high is None:
        return f"{question}: no dynamic bound"
    if low is None:
        return f"{question} ≤ {expression_text(high)}"
    if high is None:
        return f"{expression_text(low)} ≤ {question}"
    return f"{expression_text(low)} ≤ {question} ≤ {expression_text(high)}"


def contract_rules(step, question=None):
    """Explain enforced response constraints separately from prompt prose."""
    rules = []
    for contract in step["metadata"].get("response_contracts", []):
        name = contract.get("question_name")
        if contract.get("type") == "answer_key":
            for key, value in contract["answers"].items():
                if question is None or question == key:
                    rules.append(
                        f"{key}: must equal {compact(value)} before continuing"
                    )
        elif question is None or question == name:
            if contract.get("type") == "allocation_vector":
                relation = "=" if contract.get("exact", True) else "≤"
                rules.append(
                    f"{name}: total {relation} {contract['budget']}; nonnegative"
                    + ("; whole numbers" if contract.get("whole_numbers") else "")
                )
            elif contract.get("type") in {"choice_table", "strategy_table"}:
                rule = f"{name}: answer every row once"
                if contract.get("require_monotone"):
                    rule += "; option positions cannot move left in subsequent rows"
                rules.append(rule)
    return rules


def timing_summary(step, indices):
    metadata = step["metadata"]
    release, deadline = metadata.get("not_before"), metadata.get("deadline")
    if not release and not deadline:
        return ""

    def origin(config):
        name = config.get("anchor_step")
        if name is None:
            return "item opening"
        label = f"{indices[name]+1:02}" if name in indices else name
        return label + " settled"

    def seconds(value):
        return str(value).removesuffix(".0") + "s"

    if release and deadline and release["anchor_step"] == deadline.get("anchor_step"):
        parts = [
            seconds(release["seconds"])
            + "–"
            + seconds(deadline["seconds"])
            + " after "
            + origin(release)
        ]
    else:
        parts = []
        if release:
            parts.append(
                "release " + seconds(release["seconds"]) + " after " + origin(release)
            )
        if deadline:
            parts.append(
                "expires " + seconds(deadline["seconds"]) + " after " + origin(deadline)
            )
    if deadline:
        if deadline.get("on_expiry", "skip") == "answer":
            parts.append(
                "timeout: "
                + ", ".join(
                    k + "=" + compact(v) for k, v in deadline["answers"].items()
                )
            )
        else:
            parts.append("timeout: skip")
    return "; ".join(parts)


def completion_summary(step):
    policy = step["completion"]
    if policy["type"] == "first_matching_answer":
        return (
            "First "
            + policy["question_name"]
            + "="
            + compact(policy["equals"])
            + " completes the step; otherwise all assigned responses are required. Remaining uncommitted assignments are superseded."
        )
    if policy["type"] == "quorum":
        return f"{policy['count']} completed responses finish the step; remaining uncommitted assignments are superseded."
    return "All assigned participants complete."


def question_summary(step):
    summaries = []
    for q in step["questions"]:
        name = q["question_name"]
        if "question_options" in q:
            options = q["question_options"]
            answer = (
                " / ".join(map(str, options))
                if isinstance(options, list)
                else str(options)
            )
        elif q["question_type"] == "numerical":
            lo, hi = q.get("min_value"), q.get("max_value")
            answer = (
                str(lo if lo is not None else "−∞")
                + "…"
                + str(hi if hi is not None else "∞")
            )
        else:
            answer = q["question_type"].replace("_", " ")
        if name in step["metadata"].get("optional_text_questions", []):
            answer += " (optional)"
        if q["question_type"] == "matrix":
            answer = f"{len(q.get('question_items', []))} rows × " + answer
        summaries.append(name + ": " + answer)
    return "; ".join(summaries) or "No questions"


def graph(steps):
    """A dependency diagram registered to a compact decision/state ledger.

    Rows follow definition order, not elapsed time. Lanes represent exact
    assignment sets; arrows alone encode dependencies (including fan-in).
    """
    if not steps:
        return "<p>No steps are declared.</p>"
    index = {s["name"]: i for i, s in enumerate(steps)}
    lanes = list(dict.fromkeys(tuple(s["assigned"]) for s in steps))
    lane_width = 150 if len(lanes) <= 3 else 112
    flow_width = 40 + max(2, len(lanes)) * lane_width
    columns = [(flow_width + 12, 200), (flow_width + 222, 210), (flow_width + 442, 250)]
    width = flow_width + 704
    coords, rows = {}, []
    lane_names = []
    for lane in lanes:
        prefix = commonprefix(lane) if len(lane) > 1 else ""
        display = (
            (prefix + "{" + ", ".join(n[len(prefix) :] for n in lane) + "}")
            if prefix
            else (", ".join(lane) or "Unassigned")
        )
        lines = textwrap.wrap(display, width=int((lane_width - 10) / 6))
        lane_names.append(lines[:2] + (["… (select step)"] if len(lines) > 2 else []))
    header_height = max(52, max(map(len, lane_names)) * 15 + 20)
    y = header_height
    for i, step in enumerate(steps):
        state = (
            "; ".join(
                dict.fromkeys(
                    (
                        (
                            "read "
                            + str(o.get("target", "?"))
                            + (
                                " "
                                + json.dumps(o["view_parameters"], ensure_ascii=False)
                                if o.get("view_parameters")
                                else ""
                            )
                        )
                        if o.get("kind") == "read"
                        else str(o.get("target", "?"))
                        + "."
                        + str(o.get("command", "?"))
                        + "()"
                    )
                    for o in step["reads"] + step["writes"]
                )
            )
            or "—"
        )
        timing = timing_summary(step, index)
        inputs = [timing] if timing else []
        if step["condition"] is not None:
            inputs.append("if " + condition_text(step["condition"], index))
        for question, pair in step["answer_bounds"].items():
            inputs.append(bounds_text(question, pair))
        inputs.extend(contract_rules(step))
        if step["answer_inputs"]:
            inputs.append(
                "← "
                + ", ".join(
                    (f"{index[source]+1:02}" if source in index else source)
                    + "."
                    + question
                    for source, question in step["answer_inputs"]
                )
            )
        if step["history"]:
            maximum = max(
                (
                    sum(
                        person in recipients
                        for recipients in step["history_recipients"].values()
                    )
                    for person in step["assigned"]
                ),
                default=0,
            )
            inputs.append(
                f"recall ≤ {maximum} own step(s)"
                if maximum
                else "no applicable own history"
            )
        values = ", ".join(step["value_inputs"])
        if values:
            state = ((state + "; ") if state != "—" else "") + "use " + values
        cells = [question_summary(step), "; ".join(inputs) or "—", state]
        wrapped = [
            textwrap.wrap(c, width=max(12, int(w / 6.3)))
            for c, (_, w) in zip(cells, columns)
        ]
        node_lines = textwrap.wrap(step["name"], width=int((lane_width - 20) / 6.3))
        # Full content is available in the linked inspector, including very long
        # conditions/options. The overview explicitly marks abridged cells.
        wrapped = [
            lines[:2] + (["… (select step)"] if len(lines) > 2 else [])
            for lines in wrapped
        ]
        policy = step["completion"]
        completion = ""
        if policy["type"] == "first_matching_answer":
            completion = (
                "finish: first "
                + policy["question_name"]
                + "="
                + compact(policy["equals"])
                + ", else all"
            )
        elif policy["type"] == "quorum":
            completion = f"finish: {policy['count']} responses"
        if completion:
            lines = textwrap.wrap(completion, width=int(columns[0][1] / 6.3))
            wrapped[0].extend(
                lines[:2] + (["… (select step)"] if len(lines) > 2 else [])
            )
        node_lines = node_lines[:2] + (["…"] if len(node_lines) > 2 else [])
        height = max(34, max(len(lines) for lines in wrapped + [node_lines]) * 15 + 12)
        x = 40 + lanes.index(tuple(step["assigned"])) * lane_width
        coords[step["name"]] = (x, y, height)
        rows.append((step, wrapped, node_lines, y, height))
        y += height + 8
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{y+4}" viewBox="0 0 {width} {y+4}" role="img" aria-label="Workflow dependency diagram: assignment lanes, choices, conditions and state operations">',
        '<defs><marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto"><path d="M0 0 L10 5 L0 10" fill="#52616b"/></marker></defs>',
    ]

    def label(x, y, lines, cls="diagram-text"):
        return (
            f'<text x="{x}" y="{y}" class="{cls}">'
            + "".join(
                f'<tspan x="{x}" dy="{0 if n == 0 else 15}">{text(line)}</tspan>'
                for n, line in enumerate(lines)
            )
            + "</text>"
        )

    for n, lane in enumerate(lanes):
        x = 40 + n * lane_width
        full = ", ".join(lane) or "Unassigned"
        parts.append(
            f"<g><title>{text(full)}</title>"
            + label(x + 5, 18, lane_names[n], "lane-label")
            + "</g>"
        )
        parts.append(
            f'<line class="lane-rule" x1="{x+lane_width/2}" y1="{header_height-5}" x2="{x+lane_width/2}" y2="{y}"/>'
        )
    for (x, _), title in zip(
        columns, ["RESPONSE", "CONDITION / INPUTS", "STATE / CALCULATIONS"]
    ):
        parts.append(label(x, 18, [title], "column-label"))
    for i, (step, cells, node_lines, row_y, height) in enumerate(rows):
        parts.append(
            f'<line class="row-rule" x1="0" y1="{row_y+height+5}" x2="{width}" y2="{row_y+height+5}"/>'
        )
        parts.append(label(2, row_y + 22, [f"{i+1:02}"], "row-number"))
        for (x, _), lines in zip(columns, cells):
            parts.append(label(x, row_y + 20, lines))
    # Edges precede nodes so arrow crossings never obscure a step label.
    for step in steps:
        x, top, height = coords[step["name"]]
        for kind in ("after", "settled_after"):
            for parent in step[kind]:
                px, py, ph = coords[parent]
                start, end = px + lane_width / 2, x + lane_width / 2
                if index[step["name"]] - index[parent] > 1:
                    # Route long links in the lane margin, clear of intervening nodes.
                    side = px + 3
                    d = f"M {start} {py+ph-5} L {start} {py+ph+2} L {side} {py+ph+2} L {side} {top-5} L {end} {top-5} L {end} {top+5}"
                else:
                    mid = (py + ph - 5 + top + 5) / 2
                    d = f"M {start} {py+ph-5} C {start} {mid}, {end} {mid}, {end} {top+5}"
                parts.append(
                    f'<path class="dependency {kind}" data-from="step-{index[parent]}" data-to="step-{index[step["name"]]}" d="{d}" marker-end="url(#arrow)"><title>{text(parent)} → {text(step["name"])} ({kind})</title></path>'
                )
    for i, (step, cells, node_lines, row_y, height) in enumerate(rows):
        x, _, _ = coords[step["name"]]
        parts.append(
            f'<a href="#step-{i}" class="flow-link" data-step="step-{i}" aria-label="Inspect step {i+1}: {text(step["name"])}"><title>{text(step["name"])}</title><rect class="node" x="{x+8}" y="{row_y+5}" width="{lane_width-16}" height="{height-10}"/>'
            + label(x + 14, row_y + 20, node_lines, "node-label")
            + "</a>"
        )
    return "".join(parts) + "</svg>"


def payoff_tables(experiment):
    """Optional renderer for recognized matrices; never required for a report."""
    from .matrix_presentation import _sources

    tables = []
    for derived in experiment.workflow.derived_values:
        for field, expr in derived.fields.items():
            if expr.op != "payoff_matrix":
                continue
            try:
                sources = [experiment.workflow.step(n) for n in _sources(expr.args[0])]
                players = sorted(
                    a.name
                    for s in sources
                    for a in experiment.agents
                    if s.assignee.matches(a.traits)
                )
                codes = expr.options["action_codes"]
                matrix = expr.options["matrix"]
                if len(players) != 2 or len(set(players)) != 2 or len(codes) != 2:
                    continue
                names = list(codes)
                rows = []
                for a in names:
                    cells = "".join(
                        "<td>" + text(tuple(matrix[codes[a] + codes[b]])) + "</td>"
                        for b in names
                    )
                    rows.append(
                        '<tr><th scope="row">' + text(a) + "</th>" + cells + "</tr>"
                    )
                tables.append(
                    '<article class="card"><h3>'
                    + text(derived.name + "." + field)
                    + "</h3><p>Rows: "
                    + text(players[0])
                    + " · Columns: "
                    + text(players[1])
                    + ". Each cell lists payoffs in that order.</p><table><thead><tr><th>Action</th>"
                    + "".join("<th>" + text(n) + "</th>" for n in names)
                    + "</tr></thead><tbody>"
                    + "".join(rows)
                    + "</tbody></table></article>"
                )
            except (KeyError, ValueError, IndexError, TypeError):
                # Generic derived source below remains available for every operator.
                continue
    return "".join(tables)


def constants_summary(states):
    """Show common settings once without hiding per-instance differences."""
    groups = {}
    for state in states:
        for name, machine in state.get("definition", {}).get("machines", {}).items():
            groups.setdefault(name, []).append(
                (state.get("state_id", "unnamed"), machine.get("constants", {}))
            )
    sections = []
    for name, instances in groups.items():
        if not any(values for _, values in instances):
            continue
        first = instances[0][1]
        shared = {
            key: value
            for key, value in first.items()
            if all(
                key in values
                and json.dumps(values[key], sort_keys=True)
                == json.dumps(value, sort_keys=True)
                for _, values in instances
            )
        }
        varying = list(
            dict.fromkeys(
                key for _, values in instances for key in values if key not in shared
            )
        )
        summary = "<div><b>" + text(name) + "</b> "
        if len(instances) > 1:
            summary += str(len(instances)) + " instances · "
        # A roster or unit book can be much larger than the workflow itself.
        # Keep small settings visible; retain all larger values one click away.
        inline = {
            key: value
            for key, value in shared.items()
            if not isinstance(value, (dict, list)) and len(compact(value)) <= 80
        }
        structured = {key: value for key, value in shared.items() if key not in inline}
        summary += " · ".join(
            text(key) + " = <code>" + text(compact(value)) + "</code>"
            for key, value in inline.items()
        ) or ("" if structured else "No common constants")
        if structured:
            summary += (
                '<details class="constant-data"><summary>Parameter data: '
                + text(", ".join(structured))
                + '</summary><table><thead><tr><th scope="col">Parameter</th>'
                '<th scope="col">Value</th></tr></thead><tbody>'
                + "".join(
                    '<tr><th scope="row">'
                    + text(key)
                    + "</th><td><pre>"
                    + text(json.dumps(value, ensure_ascii=False, indent=2))
                    + "</pre></td></tr>"
                    for key, value in structured.items()
                )
                + "</tbody></table></details>"
            )
        if varying:
            summary += (
                '<details class="constant-variants"><summary>Values varying by instance: '
                + text(", ".join(varying))
                + "</summary><table>"
                '<thead><tr><th scope="col">State map</th><th scope="col">Values</th></tr></thead><tbody>'
                + "".join(
                    '<tr><th scope="row">'
                    + text(state_id)
                    + "</th><td>"
                    + " · ".join(
                        text(key)
                        + " = "
                        + (
                            "<code>" + text(compact(values[key])) + "</code>"
                            if key in values
                            else '<span class="muted">Not declared</span>'
                        )
                        for key in varying
                    )
                    + "</td></tr>"
                    for state_id, values in instances
                )
                + "</tbody></table></details>"
            )
        sections.append(summary + "</div>")
    return '<div class="constants">' + "".join(sections) + "</div>" if sections else ""


def render_html(experiment):
    from .explain_overview import render_overview

    data = explain_data(experiment)
    overview = render_overview(data["steps"])
    parts = [
        HEAD,
        "<header><h1>"
        + text(data["name"])
        + '</h1><p class="document-meta">Experiment definition · '
        + str(len(data["participants"]))
        + " participants · "
        + str(len(data["steps"]))
        + " steps · "
        + str(len(data["derived"]))
        + " derived values · "
        + str(len(data["states"]))
        + " state maps"
        + '</p></header><nav><a href="#flow">Workflow map</a><a href="#steps">Step details</a><a href="#participants">Participants</a><a href="#outcomes">Scoring</a><a href="#state">State rules</a></nav>',
    ]
    parts.append(constants_summary(data["states"]))
    parts.append(
        '<section id="flow"><h2>Workflow map</h2><p class="legend"><span>→ completed</span> <span>⇢ settled, including skipped</span> <span>Columns group identical assignments. Select a node to inspect.</span></p>'
        + (
            '<p class="map-note">Serial chains with the same assigned participants are folded. '
            "Chains can contain different conditions and effects; they are not inferred rounds. "
            "Vertical levels follow prerequisites, not time or synchronized execution. Select a chain to see every step.</p>"
            + overview
            + '<details id="full-flow"><summary>Complete decision and state ledger · '
            + str(len(data["steps"]))
            + " steps</summary>"
            if overview
            else ""
        )
        + '<div class="flow">'
        + graph(data["steps"])
        + "</div>"
        + '<p class="map-note">Arrows are prerequisites, not observed choices. Ledger rows follow definition order; unconnected steps may run concurrently. A false condition skips a step; skipped prerequisites can propagate skips to later steps.</p>'
        + ("</details>" if overview else "")
        + "</section>"
        + '<aside id="inspector" hidden role="dialog" aria-modal="false" aria-labelledby="inspect-title"><div class="inspector-heading"><h2 id="inspect-title"></h2><button id="close-inspector" aria-label="Close step inspector">×</button></div><div id="inspect-body"></div></aside>'
    )
    if data["repeats"] or data["pause_rules"]:
        parts.append(
            detail("Repeat-block definitions", data["repeats"])
            + detail("Workflow pause rules", data["pause_rules"])
        )
    parts.append(
        '<h2 id="steps">Step walkthrough</h2><p class="muted">Questions below are templates; values and survey routing resolve at runtime. Output access describes permissions, not what has been shown.</p><div class="controls"><label>Find a step <input id="search" type="search" placeholder="Name, participant, question…"></label><button id="expand" type="button">Expand all steps</button><button id="collapse" type="button">Collapse all steps</button></div><p id="match-count" role="status"></p>'
    )
    for i, s in enumerate(data["steps"]):
        parts.append(
            f'<details class="step" id="step-{i}"><summary><span class="number">{i+1}</span> {text(s["name"])} <span class="muted">{text(", ".join(s["assigned"]))}</span></summary><div class="step-body">'
        )
        parts.append(
            "<h3>When and who</h3><dl><dt>Assigned participants</dt><dd>"
            + text(", ".join(s["assigned"]) or "None")
            + "</dd>"
        )
        for label, key in [
            ("After completion", "after"),
            ("After settlement", "settled_after"),
        ]:
            if not s[key]:
                continue
            parts.append(
                "<dt>"
                + label
                + "</dt><dd>"
                + text(", ".join(s[key]) or "No dependencies of this kind")
                + "</dd>"
            )
        completion = s["completion"]
        desc = (
            (
                "Assigned participant completes."
                if len(s["assigned"]) == 1
                else f"All {len(s['assigned'])} assigned participants complete."
            )
            if completion["type"] == "all_assigned"
            else completion_summary(s)
        )
        parts.append("<dt>Completion</dt><dd>" + text(desc) + "</dd></dl>")
        if completion["type"] != "all_assigned":
            parts.append(detail("Completion policy", completion))
        if s["condition"]:
            parts.append(
                "<p><b>Only if:</b> <code>"
                + text(
                    condition_text(
                        s["condition"],
                        {v["name"]: n for n, v in enumerate(data["steps"])},
                    )
                )
                + "</code></p>"
                + detail("Condition", s["condition"])
            )
        timing = timing_summary(s, {v["name"]: n for n, v in enumerate(data["steps"])})
        if timing:
            parts.append(
                '<p class="timing-summary"><b>Clock:</b> '
                + text(timing)
                + ". Server time determines expiry; the interval ends at the deadline.</p>"
            )
        for key, label in [
            ("deadline", "Deadline and expiry action"),
            ("not_before", "Scheduled release"),
            ("live_observation", "Live observation"),
        ]:
            if key in s["metadata"]:
                parts.append(detail(label, s["metadata"][key]))
        parts.append("<h3>Questions and choices</h3>")
        optional = s["metadata"].get("optional_text_questions", [])
        for q in s["questions"]:
            label = (
                q["question_name"]
                + " · "
                + q["question_type"]
                + (" · optional text" if q["question_name"] in optional else "")
            )
            parts.append(
                '<article class="question"><h4>'
                + text(label)
                + '</h4><p class="verbatim">'
                + text(q.get("question_text", ""))
                + "</p>"
            )
            if q["question_type"] == "matrix":
                parts.append(
                    '<div class="choice-table-scroll" tabindex="0" role="region" '
                    'aria-label="Choice table"><table class="choice-table">'
                    "<caption>Choose one option in each row</caption>"
                    '<thead><tr><th scope="col">Decision</th>'
                    + "".join(
                        '<th scope="col">' + text(option) + "</th>"
                        for option in q.get("question_options", [])
                    )
                    + "</tr></thead><tbody>"
                    + "".join(
                        '<tr><th scope="row">'
                        + text(item)
                        + "</th>"
                        + '<td aria-label="Available option">○</td>'
                        * len(q.get("question_options", []))
                        + "</tr>"
                        for item in q.get("question_items", [])
                    )
                    + "</tbody></table></div>"
                )
            elif "question_options" in q:
                parts.append(
                    "<p><b>Options:</b> "
                    + text(json.dumps(q["question_options"], ensure_ascii=False))
                    + "</p>"
                )
            for rule in contract_rules(s, q["question_name"]):
                parts.append("<p><b>Response rule:</b> " + text(rule) + "</p>")
            if q["question_name"] in s["answer_bounds"]:
                parts.append(
                    "<p><b>Runtime bounds:</b> <code>"
                    + text(
                        bounds_text(
                            q["question_name"], s["answer_bounds"][q["question_name"]]
                        )
                    )
                    + "</code></p>"
                )
            elif q.get("min_value") is not None or q.get("max_value") is not None:
                parts.append(
                    "<p><b>Allowed range:</b> "
                    + text(
                        str(q["min_value"])
                        if q.get("min_value") is not None
                        else "unbounded"
                    )
                    + " to "
                    + text(
                        str(q["max_value"])
                        if q.get("max_value") is not None
                        else "unbounded"
                    )
                    + "</p>"
                )
            parts.append(detail("Complete question definition", q) + "</article>")
        if s["metadata"].get("question_presentation"):
            parts.append(
                "<h3>Browser instructions</h3><ul>"
                + "".join(
                    "<li>"
                    + text(name + ": " + spec["label"] + " · " + spec["details_title"])
                    + (
                        " (initially collapsed)"
                        if spec["collapsed"]
                        else " (initially open)"
                    )
                    + "</li>"
                    for name, spec in s["metadata"]["question_presentation"].items()
                )
                + "</ul><p>The full question text remains in model prompts.</p>"
            )
        tables = s["metadata"].get(
            "view_tables", s["metadata"].get("live_observation", {}).get("tables", [])
        )
        if tables:
            parts.append(
                "<h3>Participant tables</h3><p>"
                + (
                    "Live observation; the accepted display is recorded."
                    if "live_observation" in s["metadata"]
                    else "Frozen when this step opens; the same cells enter model prompts and recall."
                )
                + "</p>"
            )
            for spec in tables:
                columns = spec.get("fields", spec.get("columns", []))
                parts.append(
                    "<h4>"
                    + text(spec["title"])
                    + "</h4><p>Source: <code>"
                    + text(
                        spec["target"] + ("." + spec["rows"] if "rows" in spec else "")
                    )
                    + "</code>"
                    + (" · initially collapsed" if spec.get("collapsed") else "")
                    + (
                        " · appended rows announced; latest row shown on reconnect"
                        if spec.get("announce_new_rows")
                        else ""
                    )
                    + "</p><table><thead><tr><th>Label</th><th>Field</th></tr></thead><tbody>"
                    + "".join(
                        "<tr><td>"
                        + text(c["label"])
                        + "</td><td><code>"
                        + text(c["field"])
                        + "</code></td></tr>"
                        for c in columns
                    )
                    + "</tbody></table>"
                )
        parts.append("<h3>Inputs referenced in question templates</h3>")
        parts.append(
            "<ul>"
            + "".join("<li>" + text(r) + "</li>" for r in s["references"])
            + "</ul>"
            if s["references"]
            else "<p>No template references were detected.</p>"
        )
        parts.append(
            "<p><b>Output access:</b> "
            + text(", ".join(s["output_access"]) or "No participants selected")
            + "</p>"
        )
        if s["history"]:
            parts.append(
                "<p><b>Own-history selections:</b> Only completed source questions "
                "belonging to the recipient are recalled; skipped work contributes no history.</p><ul>"
                + "".join(
                    "<li>"
                    + text(h["source_step"] + " · " + ", ".join(h["questions"]))
                    + " — applies to: "
                    + text(
                        ", ".join(s["history_recipients"][h["source_step"]])
                        or "no assigned participant"
                    )
                    + "</li>"
                    for h in s["history"]
                )
                + "</ul>"
            )
        else:
            parts.append("<p><b>Explicit own-history selections:</b> none.</p>")
        parts.append("<h3>State reads and writes</h3>")
        if s["reads"] or s["writes"]:
            parts.append(
                "<ul>"
                + "".join(
                    "<li>" + text(state_operation(op)) + "</li>"
                    for op in s["reads"] + s["writes"]
                )
                + "</ul>"
            )
            parts.append(
                detail("Read declarations", s["reads"])
                + detail("Write declarations", s["writes"])
            )
        else:
            parts.append("<p>No shared-state operations.</p>")
        parts.append(
            detail("Presentation and other step metadata", s["metadata"])
            + detail(
                "Full step, including survey routing and response constraints",
                s["source"],
            )
            + "</div></details>"
        )
    parts.append(
        '<h2 id="participants">Participants and execution</h2><table class="roster"><thead><tr><th>Participant</th><th>Executor</th><th>Traits / instruction</th></tr></thead><tbody>'
    )
    for p in data["participants"]:
        executor = p["executor"]
        options = executor["options"]
        label = executor["kind"]
        if label == "llm":
            label += (
                " · "
                + str(options.get("service", "unspecified service"))
                + " / "
                + str(options.get("model", "unspecified model"))
            )
        parts.append(
            "<tr><th>"
            + text(p["name"])
            + "</th><td>"
            + text(label)
            + "</td><td>"
            + text(", ".join(str(k) + "=" + str(v) for k, v in p["traits"].items()))
            + "<details><summary>Instruction and executor settings</summary><p>"
            + text(p["instruction"])
            + "</p>"
            + literal(executor)
            + "</details></td></tr>"
        )
    parts.append("</tbody></table>")
    parts.append(
        '<h2 id="outcomes">Derived values and scoring</h2>' + payoff_tables(experiment)
    )
    if not data["derived"]:
        parts.append(
            "<p>No workflow derived values are declared. State-machine commands or other declared mechanisms may still determine outcomes.</p>"
        )
    for d in experiment.workflow.derived_values:
        from .expression_syntax import format_expression

        formula_rows = "".join(
            "<tr><th>"
            + text(name)
            + "</th><td><code>"
            + text(format_expression(expression))
            + "</code></td></tr>"
            for name, expression in d.fields.items()
            if expression.op != "payoff_matrix"
        )
        parts.append(
            '<article class="card"><h3>'
            + text(d.name)
            + "</h3><p>Depends on: "
            + text(", ".join(sorted(d.dependencies)) or "No step dependencies")
            + "</p>"
            + (
                "<table><thead><tr><th>Field</th><th>Formula</th></tr></thead><tbody>"
                + formula_rows
                + "</tbody></table>"
                if formula_rows
                else ""
            )
            + detail("Expression definitions", d.to_dict()["fields"])
            + "</article>"
        )
    parts.append('<h2 id="state">Shared-state definitions</h2>')
    if not data["states"]:
        parts.append(
            "<p>No shared-state maps are declared. Accepted answers and step progress still persist in the workflow store.</p>"
        )
    for state in data["states"]:
        parts.append(
            '<article class="card"><h3>'
            + text(state.get("state_id", "unnamed"))
            + "</h3>"
        )
        for name, machine in state.get("definition", {}).get("machines", {}).items():
            parts.append(
                "<p><b>Machine "
                + text(name)
                + "</b> · "
                + text(machine.get("name", ""))
                + "</p>"
            )
            parts.append(
                "<p>Fields: "
                + text(", ".join(machine.get("fields", {})) or "None")
                + "</p>"
            )
            parts.append(
                "<p>Commands: "
                + text(", ".join(machine.get("commands", {})) or "None")
                + "</p>"
            )
            parts.append(
                '<details class="machine-rules"><summary>Command rules and effects</summary>'
            )
            for command, spec in machine.get("commands", {}).items():
                parts.append(
                    "<h4>"
                    + text(name + "." + command)
                    + "</h4><table><thead><tr><th>Operation</th><th>Target</th><th>Expression</th><th>When</th></tr></thead><tbody>"
                )
                for effect in spec.get("effects", []):
                    parts.append(
                        "<tr><td>"
                        + text(effect.get("op", "?"))
                        + "</td><td>"
                        + text(effect.get("target", ""))
                        + "</td><td><code>"
                        + text(", ".join(compact(a) for a in effect.get("args", [])))
                        + "</code></td><td><code>"
                        + text(compact(effect.get("options", {}).get("when", True)))
                        + "</code></td></tr>"
                    )
                parts.append("</tbody></table>")
                parts.append(detail("Complete command: " + command, spec))
            parts.append("</details>")
        parts.append("</article>")
        parts.append(
            detail("State map: " + str(state.get("state_id", "unnamed")), state)
        )
    if data["state_definitions"]:
        parts.append(
            detail(
                "Shared definitions referenced by $state_definition",
                data["state_definitions"],
            )
        )
    parts.append(
        "<h2>Experiment metadata</h2>"
        + detail(
            "Instructions, presentation bindings, and other experiment metadata",
            data["metadata"],
        )
    )
    parts.append(
        "<footer><p>Saved definition · No model calls or participant submissions · Full experimenter view. This report shows declared structure, not run results.</p><p>Definition fingerprint: <code>"
        + text(data["fingerprint"])
        + "</code></p></footer>"
        + SCRIPT
        + "</main></body></html>"
    )
    return "".join(parts)


HEAD = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Experiment definition</title><style>
*{box-sizing:border-box}body{margin:0;background:#fff;color:#242b30;font:13px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}main{max-width:1600px;margin:auto;padding:22px 28px}h1{font-size:23px;line-height:1.25;font-weight:600;letter-spacing:-.025em;margin:0 0 5px}h2{font-size:16px;font-weight:650;margin:24px 0 8px}h3{font-size:14px;margin:15px 0 5px}h4{font-size:13px;margin:6px 0}p{margin:6px 0}a{color:#225f7b;text-underline-offset:3px}.document-meta,.muted,.map-note{color:#657078}.document-meta{font-size:12px}nav{display:flex;gap:20px;flex-wrap:wrap;font-size:12px;padding:8px 0;border-bottom:1px solid #bfc6ca}nav a{text-decoration:none}.constants{font-size:12px;padding:9px 0;border-bottom:1px solid #e3e6e8}.constants b{margin-right:12px}#flow h2{margin-top:14px}.legend{display:flex;gap:20px;flex-wrap:wrap;font-size:11px;color:#59636a;margin-bottom:10px}.map-note{font-size:11px;max-width:1100px;margin-top:8px}.flow{overflow:auto;width:100%;border-bottom:1px solid #bfc6ca}.flow svg{display:block;max-width:100%;height:auto;min-width:1000px;font-family:inherit}.lane-rule{stroke:#e1e5e8;stroke-dasharray:2 4}.row-rule{stroke:#edf0f1}.dependency{fill:none;stroke:#52616b;stroke-width:1.3}.dependency.settled_after{stroke-dasharray:4 3}.dependency.active{stroke:#006b91;stroke-width:2.5}.node{fill:#fff;stroke:#8b969d;stroke-width:1}.flow-link:hover .node,.flow-link:focus .node,.flow-link.selected .node{fill:#eef6f8;stroke:#006b91;stroke-width:2}.diagram-text{font-size:12px;fill:#364149}.node-label{font-size:11px;fill:#213d4b;font-weight:550}.row-number{font-size:11px;fill:#7e898f;font-variant-numeric:tabular-nums}.lane-label{font-size:11px;fill:#242b30;font-weight:600}.column-label{font-size:10px;letter-spacing:.6px;fill:#657078}.step{border-top:1px solid #d9dfe2;scroll-margin-top:20px}.step:last-of-type{border-bottom:1px solid #d9dfe2}.step>summary{padding:8px 4px}.step[open]>summary{background:#f3f6f7}.step-body{padding:4px 14px 16px;max-width:1100px}.number{font-variant-numeric:tabular-nums;display:inline-block;color:#657078;min-width:24px}.step summary .muted{font-size:12px;font-weight:400;margin-left:14px}details{overflow-wrap:anywhere}summary{cursor:pointer;font-weight:550;padding:5px 0}.source{font-size:12px;color:#52616b}pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#f6f7f8;padding:10px;font:11px/1.5 ui-monospace,monospace;max-height:360px;overflow:auto}.card{border-top:1px solid #d9dfe2;padding:8px 0;min-width:0;margin:8px 0}.card h3{margin-top:0}dl{display:grid;grid-template-columns:150px 1fr;gap:4px}dt{font-weight:550}dd{margin:0}.question{border-left:2px solid #b2c3ca;padding:2px 12px;margin:10px 0}.verbatim{white-space:pre-wrap;overflow-wrap:anywhere}.choice-table-scroll{max-width:100%;overflow:auto;margin:8px 0}.choice-table{table-layout:auto}.choice-table caption{text-align:left;color:#657078;margin-bottom:4px}.choice-table th:not(:first-child),.choice-table td{text-align:center;min-width:36px;white-space:nowrap}.choice-table th[scope=row]{font-weight:400;min-width:150px}.choice-table th:first-child{position:sticky;left:0;background:#fff}.choice-table thead th:first-child{background:#f6f7f8}.controls{display:flex;align-items:center;gap:12px;flex-wrap:wrap}input,button{font:inherit;padding:5px 9px;border:1px solid #bcc6cb;border-radius:2px;background:white;color:#263e49}button{cursor:pointer}button:hover{background:#eef3f5}#match-count{font-size:11px;color:#657078}table{border-collapse:collapse;width:100%;table-layout:fixed;font-size:12px}th,td{border-bottom:1px solid #d9dfe2;padding:6px 8px;text-align:left;vertical-align:top;overflow-wrap:anywhere}th{font-weight:600}thead{background:#f6f7f8}.roster th:first-child{width:24%}.roster th:nth-child(2){width:25%}footer{border-top:1px solid #bfc6ca;margin-top:24px;padding-top:10px;font-size:11px;color:#657078}code{font:11px/1.5 ui-monospace,monospace;overflow-wrap:anywhere}#inspector{position:fixed;right:18px;top:18px;bottom:18px;width:min(510px,calc(100vw - 24px));overflow:auto;background:white;border:1px solid #8b969d;box-shadow:0 5px 25px #0002;z-index:10;padding:0 18px 18px}.inspector-heading{position:sticky;top:0;display:flex;align-items:center;justify-content:space-between;gap:8px;background:white;border-bottom:1px solid #bfc6ca;padding:10px 0}.inspector-heading h2{margin:0;font-size:15px}#close-inspector{font-size:20px;border:0;line-height:1}#inspect-body .step-body{padding:0}#inspect-body dl{grid-template-columns:120px 1fr}[hidden]{display:none!important}@media(max-width:600px){main{padding:16px 12px}h1{font-size:21px}.legend{gap:5px 12px}.flow svg{max-width:none}dl{grid-template-columns:1fr}dd{margin-bottom:4px}.controls>*{max-width:100%}input{max-width:100%}.step summary .muted{display:block;margin-left:24px}nav{gap:12px}.roster{table-layout:auto}.roster th:first-child,.roster th:nth-child(2){width:auto}}@media print{.controls,#inspector{display:none}.flow,pre{max-height:none;overflow:visible}.flow svg{min-width:0}main{padding:0}details.step{break-inside:avoid}}
.overview-scroll{overflow:auto;max-width:100%;border-bottom:1px solid #bfc6ca}.chain-overview{display:block;font-family:inherit}.overview-edge{fill:none;stroke:#52616b;stroke-width:1.3}.overview-edge.settled_after{stroke-dasharray:4 3}.overview-edge.active{stroke:#006b91;stroke-width:2.5}.chain-link:hover .node,.chain-link:focus .node,.chain-link.selected .node{fill:#eef6f8;stroke:#006b91;stroke-width:2}.chain-members{list-style:none;padding:0}.chain-members li{padding:5px 0;border-bottom:1px solid #edf0f1}#full-flow>summary{margin-top:8px;font-size:12px}
</style></head><body><main>"""

SCRIPT = """<script>
const steps=[...document.querySelectorAll('details.step')],search=document.querySelector('#search');
function filter(){const term=search.value.toLowerCase();let n=0;for(const step of steps){step.hidden=!step.textContent.toLowerCase().includes(term);if(!step.hidden)n++;}document.querySelector('#match-count').textContent=n+' of '+steps.length+' steps';}
search.addEventListener('input',filter);filter();
document.querySelector('#expand').onclick=()=>steps.filter(s=>!s.hidden).forEach(s=>s.open=true);
document.querySelector('#collapse').onclick=()=>steps.forEach(s=>s.open=false);
const inspector=document.querySelector('#inspector');let lastLink;
function closeInspector(){inspector.hidden=true;if(lastLink)lastLink.focus();}
document.querySelector('#close-inspector').onclick=closeInspector;
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&!inspector.hidden)closeInspector();});
function inspectStep(link){
 search.value='';filter();const step=document.getElementById(link.dataset.step);step.open=true;
 document.querySelectorAll('.flow-link').forEach(a=>a.classList.toggle('selected',a.dataset.step===link.dataset.step));
 document.querySelectorAll('.dependency').forEach(p=>p.classList.toggle('active',p.dataset.from===link.dataset.step||p.dataset.to===link.dataset.step));
 document.querySelector('#inspect-title').textContent=step.querySelector('summary').textContent;
 document.querySelector('#inspect-body').replaceChildren(step.querySelector('.step-body').cloneNode(true));
 inspector.hidden=false;if(!link.classList.contains('chain-step-link'))lastLink=link;
 document.querySelector('#close-inspector').focus();
}
document.addEventListener('click',e=>{
 const stepLink=e.target.closest('.flow-link,.chain-step-link');
 if(stepLink){e.preventDefault();inspectStep(stepLink);return;}
 const link=e.target.closest('.chain-link');if(!link)return;
 e.preventDefault();const chain=document.getElementById(link.dataset.chain);
 document.querySelectorAll('.chain-link').forEach(a=>a.classList.toggle('selected',a===link));
 document.querySelectorAll('.overview-edge').forEach(p=>p.classList.toggle('active',p.dataset.from===link.dataset.chain||p.dataset.to===link.dataset.chain));
 document.querySelector('#inspect-title').textContent=chain.dataset.title;
 document.querySelector('#inspect-body').replaceChildren(chain.content.cloneNode(true));
 inspector.hidden=false;lastLink=link;document.querySelector('#close-inspector').focus();
});
</script>"""
