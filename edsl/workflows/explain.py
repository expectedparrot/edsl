"""Offline, deterministic documentation of any portable workflow experiment."""

from html import escape
import json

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
        return "Read the declared view of " + location + "."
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
        survey = step.survey.to_dict()
        refs = sorted({reference(r) for r in template_references(survey)})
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
                "questions": survey["questions"],
                "references": refs,
                "history": [h.to_dict() for h in step.participant_history],
                "reads": step.to_dict()["reads"],
                "writes": step.to_dict()["writes"],
                "metadata": dict(step.metadata),
                "source": step.to_dict(),
            }
        )
    return {
        "name": workflow.name,
        "fingerprint": definition_fingerprint(experiment.to_dict()),
        "participants": participants,
        "steps": steps,
        "derived": [d.to_dict() for d in workflow.derived_values],
        "states": [s.to_dict() for s in experiment.states],
        "repeats": [r.to_dict() for r in workflow.repeat_blocks],
        "pause_rules": [r.to_dict() for r in workflow.pause_rules],
        "metadata": experiment.metadata,
    }


def graph(steps):
    if not steps:
        return "<p>No steps are declared.</p>"
    # Longest dependency depth preserves branching and fan-in. All nodes use
    # generated IDs; experiment names are text, never DOM identifiers or code.
    depth, layers, coords = {}, {}, {}
    index = {s["name"]: i for i, s in enumerate(steps)}
    for step in steps:
        level = max(
            (depth[p] + 1 for p in step["after"] + step["settled_after"]), default=0
        )
        depth[step["name"]] = level
        layers.setdefault(level, []).append(step)
    width = max(760, max(len(layer) for layer in layers.values()) * 280 + 40)
    height = len(layers) * 100 + 40
    for level, layer in layers.items():
        for column, s in enumerate(layer):
            coords[s["name"]] = (
                (width - len(layer) * 280) / 2 + column * 280 + 10,
                20 + level * 100,
            )
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" role="img" aria-label="Workflow dependency diagram">',
        '<defs><marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse"><path d="M 0 0 L 10 5 L 0 10 z" fill="#69848b"/></marker></defs>',
    ]
    for s in steps:
        x, y = coords[s["name"]]
        for kind in ("after", "settled_after"):
            for parent in s[kind]:
                px, py = coords[parent]
                dash = ' stroke-dasharray="6 4"' if kind == "settled_after" else ""
                parts.append(
                    f'<path d="M {px+130} {py+64} C {px+130} {py+82}, {x+130} {y-18}, {x+130} {y}" fill="none" stroke="#69848b" stroke-width="2"{dash} marker-end="url(#arrow)"/>'
                )
    for s in steps:
        x, y = coords[s["name"]]
        i = index[s["name"]]
        caption = ", ".join(s["assigned"]) or "No assigned participants"
        title = s["name"]
        short = title if len(title) <= 30 else title[:27] + "…"
        caption = caption if len(caption) <= 36 else caption[:33] + "…"
        parts.append(
            f'<a href="#step-{i}" class="flow-link" data-step="step-{i}"><title>{text(title)}: {text(", ".join(s["assigned"]))}</title><rect x="{x}" y="{y}" width="260" height="64" rx="9" fill="{ "#fff4df" if s["condition"] else "#e9f4f1"}" stroke="#82aaa5"/><text x="{x+12}" y="{y+25}" font-size="14" font-weight="650">{text(short)}</text><text x="{x+12}" y="{y+46}" font-size="12">{text(caption)}</text></a>'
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


def render_html(experiment):
    data = explain_data(experiment)
    parts = [
        HEAD,
        '<header><p class="eyebrow">EDSL · Experiment walkthrough</p><h1>'
        + text(data["name"])
        + "</h1>",
        '<p class="lead">Who acts, what they see, what changes, and what happens next.</p>',
        "<p>This report describes the saved definition. It does not execute the experiment, predict participant choices, or show completed run data.</p></header>",
        '<nav><a href="#participants">Participants</a><a href="#flow">Flow</a><a href="#steps">Steps</a><a href="#outcomes">Derived values</a><a href="#state">Shared state</a></nav>',
        '<section class="metrics">',
    ]
    for n, label in [
        (len(data["participants"]), "participants"),
        (len(data["steps"]), "defined steps"),
        (len(data["derived"]), "derived values"),
        (len(data["states"]), "state maps"),
    ]:
        parts.append(f"<div><strong>{n}</strong><span>{label}</span></div>")
    parts.append(
        '</section><h2 id="participants">Participants and execution</h2><div class="cards">'
    )
    for p in data["participants"]:
        executor = p["executor"]
        options = executor["options"]
        kind = executor["kind"]
        label = kind
        if kind == "llm":
            label += (
                " · "
                + str(options.get("service", "unspecified service"))
                + " / "
                + str(options.get("model", "unspecified model"))
            )
        parts.append(
            '<article class="card"><h3>'
            + text(p["name"])
            + "</h3><p>"
            + text(label)
            + "</p>"
            + detail("Traits", p["traits"])
            + '<details><summary>Participant instruction</summary><p class="verbatim">'
            + text(p["instruction"])
            + "</p></details></article>"
        )
    parts.append(
        '</div><h2 id="flow">Workflow map</h2><p>Click a step to open its details. Solid arrows wait for successful completion; dashed arrows wait for settlement (including a skipped branch). Amber nodes have conditions. The map shows declared dependencies, not an observed execution path.</p><div class="flow">'
        + graph(data["steps"])
        + "</div>"
    )
    if data["repeats"] or data["pause_rules"]:
        parts.append(
            detail("Repeat-block definitions", data["repeats"])
            + detail("Workflow pause rules", data["pause_rules"])
        )
    parts.append(
        '<h2 id="steps">Step walkthrough</h2><div class="controls"><label>Find a step <input id="search" type="search" placeholder="Name, participant, question…"></label><button id="expand" type="button">Expand all steps</button><button id="collapse" type="button">Collapse all steps</button></div><p id="match-count" role="status"></p>'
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
                "The assigned participant must complete this step."
                if len(s["assigned"]) == 1
                else f"All {len(s['assigned'])} assigned participants must complete this step."
            )
            if completion["type"] == "all_assigned"
            else "Completion policy: " + completion["type"] + " (definition below)."
        )
        parts.append("<dt>Completion</dt><dd>" + text(desc) + "</dd></dl>")
        if completion["type"] != "all_assigned":
            parts.append(detail("Completion policy", completion))
        if s["condition"]:
            parts.append(
                "<p>Availability is conditional; satisfying dependencies alone is not sufficient.</p>"
                + detail("Condition", s["condition"])
            )
        for key, label in [
            ("deadline", "Deadline and expiry action"),
            ("not_before", "Scheduled release"),
            ("live_observation", "Live observation"),
        ]:
            if key in s["metadata"]:
                parts.append(detail(label, s["metadata"][key]))
        parts.append(
            '<h3>Questions and choices</h3><p class="muted">Question templates are filled at runtime. Survey routing can skip questions; this list is not a prediction of answers or a rendered model prompt.</p>'
        )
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
            if "question_options" in q:
                parts.append(
                    "<p><b>Options:</b> "
                    + text(json.dumps(q["question_options"], ensure_ascii=False))
                    + "</p>"
                )
            parts.append(detail("Complete question definition", q) + "</article>")
        parts.append(
            "<h3>Information available to this step</h3><p><b>Statically identifiable references:</b></p>"
        )
        parts.append(
            "<ul>"
            + "".join("<li>" + text(r) + "</li>" for r in s["references"])
            + "</ul>"
            if s["references"]
            else "<p>No template references were detected.</p>"
        )
        parts.append(
            '<p class="muted">Dynamic references are marked rather than guessed. Permissions do not imply that an output has already been produced or displayed.</p>'
        )
        parts.append(
            "<p><b>Who may access this step’s outputs:</b> "
            + text(", ".join(s["output_access"]) or "No participants selected")
            + "</p>"
        )
        if s["history"]:
            parts.append(
                "<p><b>Explicit recall of earlier own work:</b></p><ul>"
                + "".join(
                    "<li>"
                    + text(h["source_step"] + " · " + ", ".join(h["questions"]))
                    + "</li>"
                    for h in s["history"]
                )
                + "</ul>"
            )
        else:
            parts.append(
                "<p>No explicit participant-history selections for this step. Other input references above can still supply earlier information.</p>"
            )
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
            parts.append(
                "<p>No shared-state reads or writes declared on this step.</p>"
            )
        parts.append(
            detail("Presentation and other step metadata", s["metadata"])
            + detail(
                "Full step, including survey routing and response constraints",
                s["source"],
            )
            + "</div></details>"
        )
    parts.append(
        '<h2 id="outcomes">Derived values and scoring</h2><p>These expressions calculate values from workflow evidence. They are separate from participant answers. Recognized two-player payoff matrices appear as tables; all other expressions retain their complete definitions below.</p>'
        + payoff_tables(experiment)
    )
    if not data["derived"]:
        parts.append(
            "<p>No workflow derived values are declared. State-machine commands or other declared mechanisms may still determine outcomes.</p>"
        )
    for d in experiment.workflow.derived_values:
        parts.append(
            '<article class="card"><h3>'
            + text(d.name)
            + "</h3><p>Depends on: "
            + text(", ".join(sorted(d.dependencies)) or "No step dependencies")
            + "</p>"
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
        parts.append("</article>")
        parts.append(
            detail("State map: " + str(state.get("state_id", "unnamed")), state)
        )
    parts.append(
        "<h2>Experiment metadata</h2>"
        + detail(
            "Instructions, presentation bindings, and other experiment metadata",
            data["metadata"],
        )
    )
    parts.append(
        "<footer><p>Generated deterministically from a validated WorkflowExperiment. No model calls or participant submissions were made. This is an experimenter view of the full definition, not a participant-specific view.</p><p>Definition fingerprint: <code>"
        + text(data["fingerprint"])
        + "</code></p></footer>"
        + SCRIPT
        + "</main></body></html>"
    )
    return "".join(parts)


HEAD = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>EDSL experiment walkthrough</title><style>
*{box-sizing:border-box}body{margin:0;background:#f5f7f6;color:#18313d;font:16px/1.6 system-ui,sans-serif}main{max-width:1180px;margin:auto;padding:48px 24px}h1{font-size:clamp(30px,5vw,48px);line-height:1.15;letter-spacing:-.03em}h2{font-size:27px;margin:38px 0 16px}h3{font-size:19px}h4{font-size:16px;margin:8px 0}.eyebrow{font-size:12px;font-weight:750;letter-spacing:.12em;text-transform:uppercase;color:#11686b}.lead{font-size:22px}header{max-width:880px}a{color:#0d6466}nav{display:flex;gap:18px;flex-wrap:wrap;margin:24px 0}.metrics{display:grid;grid-template-columns:repeat(4,1fr);gap:12px}.metrics div,.card{background:white;border:1px solid #d2e0df;border-radius:10px;padding:18px}.metrics strong{font-size:30px;display:block}.metrics span,.muted{color:#567078}.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:14px}.card{margin-bottom:14px;min-width:0}.card h3{margin-top:0}details{overflow-wrap:anywhere}summary{cursor:pointer;font-weight:650;padding:10px 0}pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#f1f5f5;padding:14px;border-radius:6px;font:13px/1.5 ui-monospace,monospace;max-height:420px;overflow:auto}.source{font-size:14px}.flow{max-height:440px;overflow:auto;border:1px solid #cddcda;border-radius:10px;background:white;padding:8px}.flow svg{display:block;font-family:system-ui,sans-serif}.flow a:hover rect,.flow a:focus rect{stroke:#093f44;stroke-width:3}.step{margin:12px 0;border:1px solid #cbdcda;border-radius:10px;background:white}.step>summary{padding:16px}.step[open]>summary{background:#eaf3f1}.step-body{padding:0 22px 20px}.number{display:inline-block;color:#11686b;font-weight:750;min-width:28px}.step summary .muted{font-size:13px;font-weight:400;margin-left:10px}dl{display:grid;grid-template-columns:180px 1fr;gap:8px}dt{font-weight:650}dd{margin:0}.question{border-left:3px solid #8db7ad;padding:8px 16px;margin:16px 0;background:#f7faf9}.verbatim{white-space:pre-wrap;overflow-wrap:anywhere}.controls{display:flex;align-items:end;gap:12px;flex-wrap:wrap}input,button{font:inherit;padding:9px 12px;border:1px solid #9eb8b8;border-radius:6px;background:white;color:#18313d}label input{display:block}button{cursor:pointer}button:hover{background:#eaf3f1}table{border-collapse:collapse;width:100%;table-layout:fixed}th,td{border:1px solid #d2e0df;padding:12px;text-align:center;overflow-wrap:anywhere}footer{border-top:1px solid #cbdcda;margin-top:40px;padding-top:20px;font-size:13px;color:#567078}code{overflow-wrap:anywhere}[hidden]{display:none!important}@media(max-width:600px){main{padding:24px 14px}.metrics{grid-template-columns:1fr 1fr}.cards{grid-template-columns:1fr}dl{grid-template-columns:1fr}.step-body{padding:0 14px 16px}dd{margin-bottom:8px}.controls>*{max-width:100%}input{max-width:100%}}@media print{.controls{display:none}.flow,pre{max-height:none}body{background:white}}
</style></head><body><main>"""

SCRIPT = """<script>
const steps=[...document.querySelectorAll('details.step')],search=document.querySelector('#search');
function filter(){const term=search.value.toLowerCase();let n=0;for(const step of steps){step.hidden=!step.textContent.toLowerCase().includes(term);if(!step.hidden)n++;}document.querySelector('#match-count').textContent=n+' of '+steps.length+' steps';}
search.addEventListener('input',filter);filter();
document.querySelector('#expand').onclick=()=>steps.filter(s=>!s.hidden).forEach(s=>s.open=true);
document.querySelector('#collapse').onclick=()=>steps.forEach(s=>s.open=false);
for(const link of document.querySelectorAll('.flow-link'))link.addEventListener('click',()=>{search.value='';filter();const step=document.getElementById(link.dataset.step);step.open=true;requestAnimationFrame(()=>step.scrollIntoView({block:'start',behavior:'smooth'}));});
</script>"""
