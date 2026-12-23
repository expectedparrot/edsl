"""Offline, text-only inspection of saved hosted-run evidence."""

import json
import re
from html import escape
from pathlib import Path

from filelock import FileLock

from edsl.workflows.hosted_export import validate_run_record


def render_run_html(record):
    """Render evidence as inert data; never execute a saved form or presentation."""
    experiment = validate_run_record(record, record.get("id"))
    data = {
        "record": record,
        "steps": [
            {
                "name": s.name,
                "after": list(s.after),
                "settled_after": list(s.settled_after),
            }
            for s in experiment.workflow.steps
        ],
        "participants": [a.name for a in experiment.agents],
    }
    # The JSON script element must not be terminable by participant/model text.
    encoded = json.dumps(data, ensure_ascii=True, allow_nan=False).replace(
        "<", "\\u003c"
    )
    template = experiment.metadata.get("template")
    title = (
        template.get("name", "Experiment run")
        if isinstance(template, dict)
        else experiment.workflow.name or "Experiment run"
    )
    values = {"__TITLE__": escape(str(title)), "__DATA__": encoded}
    return re.sub(r"__TITLE__|__DATA__", lambda match: values[match[0]], _HTML)


def save_run_html(record, path):
    """Save a private new snapshot without contacting the server."""
    from edsl.cli_shared import private_output

    path = Path(path)
    if path.suffix.lower() != ".html":
        raise ValueError("Use an .html output path for a run review")
    document = render_run_html(record)
    path.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(str(path.with_name(f".{path.name}.lock")), timeout=0):
        if path.exists() or path.is_symlink():
            raise ValueError("Choose a new HTML output path for this snapshot")
        with private_output(path) as temporary:
            temporary.write_text(document, encoding="utf-8")
    return {"id": record["id"], "path": str(path), "model_calls": 0}


_HTML = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src 'none'; connect-src 'none'; base-uri 'none'; form-action 'none'">
<title>__TITLE__ · Run evidence</title>
<style>
:root {
  font: 14px/1.4 system-ui, sans-serif;
  color: #172b35;
  background: #fff;
}
* {
  box-sizing: border-box;
}
body {
  margin: 0;
  padding: 20px 24px;
}
h1 {
  font-size: 22px;
  margin: 0;
}
h2 {
  font-size: 17px;
  margin: 16px 0 8px;
}
p {
  margin: 6px 0;
}
.muted,
small {
  color: #53636c;
}
small {
  font-size: 12px;
}
header {
  border-bottom: 1px solid #9daab1;
  padding-bottom: 12px;
}
nav {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin: 12px 0;
}
button,
input {
  font: inherit;
}
button {
  cursor: pointer;
  background: white;
  border: 1px solid #abb7bd;
  border-radius: 3px;
  padding: 5px 8px;
  color: inherit;
}
button:hover {
  background: #edf3f5;
}
button:focus-visible,
a:focus-visible,
input:focus-visible {
  outline: 3px solid #006d9c;
  outline-offset: 2px;
}
nav button[aria-pressed="true"] {
  background: #193c4d;
  color: white;
}
#summary {
  font-variant-numeric: tabular-nums;
}
#search {
  width: min(100%, 440px);
  padding: 6px;
  border: 1px solid #8799a2;
}
#matrix-wrap {
  position: relative;
  overflow: auto;
  max-height: 70vh;
  border-top: 1px solid #82939c;
  border-bottom: 1px solid #82939c;
  margin-top: 10px;
  padding-left: 58px;
}
table {
  border-collapse: collapse;
  width: 100%;
  font-variant-numeric: tabular-nums;
}
th,
td {
  border-bottom: 1px solid #d9e0e3;
  padding: 5px 8px;
  vertical-align: top;
  text-align: left;
}
thead th {
  position: sticky;
  top: 0;
  background: #f0f3f4;
  z-index: 2;
}
thead th small {
  display: block;
}
tbody th {
  font-weight: 500;
  min-width: 205px;
  max-width: 270px;
}
td {
  min-width: 150px;
  max-width: 250px;
}
.step-name {
  display: block;
  overflow-wrap: anywhere;
}
.deps {
  font-size: 11px;
  color: #53636c;
}
.deps button {
  font-size: 11px;
  border: 0;
  padding: 0 3px;
  text-decoration: underline;
}
.item {
  display: block;
  width: 100%;
  text-align: left;
  border: 0;
  border-left: 3px solid #a3b0b6;
  border-radius: 0;
  padding: 3px 7px;
  margin-bottom: 2px;
  min-height: 43px;
}
.item.completed {
  border-color: #23716b;
}
.item.failed {
  border-color: #a53732;
}
.item.timeout {
  border-color: #9b6719;
  background: #fff8e9;
}
.item.skipped {
  border-color: #bec5ca;
  color: #59656c;
  background: #f4f5f6;
}
.item small {
  display: block;
}
.answer {
  display: block;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 220px;
}
.not-assigned {
  color: #8c989f;
}
#connections {
  position: absolute;
  top: 0;
  left: 0;
  width: 58px;
  pointer-events: none;
}
.edge {
  stroke: #8a9da7;
  fill: none;
  stroke-width: 1;
}
.edge.settled {
  stroke-dasharray: 3 3;
}
.edge.selected {
  stroke: #006d9c;
  stroke-width: 2;
}
.node {
  fill: #526d7a;
}
tr.highlight {
  background: #eef6fa;
}
#ledger {
  max-height: 70vh;
  overflow: auto;
  border-top: 1px solid #82939c;
  margin-top: 10px;
}
#ledger button {
  border: 0;
  text-decoration: underline;
  text-align: left;
}
#ledger td {
  max-width: 500px;
  overflow-wrap: anywhere;
}
.preview {
  max-height: 3em;
  overflow: hidden;
}
pre {
  font: 12px/1.5 ui-monospace, monospace;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  background: #f4f6f7;
  padding: 10px;
  margin: 6px 0;
  max-height: 420px;
  overflow: auto;
}
details {
  border-top: 1px solid #c8d1d6;
  margin-top: 9px;
  padding-top: 7px;
}
summary {
  cursor: pointer;
  font-weight: 600;
}
dialog {
  margin: 0 0 0 auto;
  height: 100dvh;
  max-height: 100dvh;
  width: min(720px, 100%);
  max-width: 100%;
  border: 0;
  border-left: 1px solid #8a9ba5;
  padding: 18px;
  overflow: auto;
  color: inherit;
}
dialog::backdrop {
  background: #142f3b55;
}
.dialog-head {
  position: sticky;
  top: -18px;
  background: white;
  padding: 8px 0;
  z-index: 1;
  display: flex;
  align-items: start;
  justify-content: space-between;
  gap: 12px;
}
.dialog-head h2 {
  margin: 0;
  overflow-wrap: anywhere;
}
.question {
  padding: 7px 0;
  border-top: 1px solid #d9e0e3;
}
.question p {
  white-space: pre-wrap;
}
#notice {
  font-size: 12px;
  margin-top: 10px;
  max-width: 1100px;
}
.legend {
  font-size: 12px;
  margin: 6px 0;
}
.legend span {
  margin-right: 14px;
}
.empty {
  padding: 16px;
  color: #53636c;
}
[hidden] {
  display: none !important;
}
@media (max-width: 600px) {
  body {
    padding: 12px;
  }
  h1 {
    font-size: 19px;
  }
  #matrix-wrap,
  #ledger {
    max-height: 65vh;
  }
  tbody th {
    min-width: 180px;
  }
}
</style></head><body>
<header><h1>__TITLE__ <span class="muted">/ Run evidence</span></h1><p id="identity" class="muted"></p><p id="summary"></p></header>
<details id="notice"><summary>Evidence notes: timeouts, exposure, and model provenance</summary><p>Saved evidence, including unfinished assignments. Timeout defaults are not participant choices. A frozen form or recorded display is not proof of human attention. Model evidence retains its recorded source; it is not independent proof of provider authorship.</p></details>
<nav aria-label="Evidence views"></nav>
<label for="search">Find in current view </label><input id="search" type="search" placeholder="Step, participant, answer, event…">
<p id="view-note" class="muted"></p>
<div id="matrix-wrap" tabindex="0" role="region" aria-label="Assignments and dependencies; scroll to see all participants"><svg id="connections" aria-hidden="true"></svg><table id="matrix"><thead></thead><tbody></tbody></table></div>
<div id="ledger" tabindex="0" role="region" aria-label="Evidence records" hidden><table><thead></thead><tbody></tbody></table></div>
<dialog aria-labelledby="detail-title"><div class="dialog-head"><h2 id="detail-title"></h2><button id="close" aria-label="Close details">Close ×</button></div><div id="detail"></div></dialog>
<script type="application/json" id="run-data">__DATA__</script>
<script>
"use strict";
const { record: r, steps, participants } = JSON.parse(
  document.querySelector("#run-data").textContent
);
const $ = (s) => document.querySelector(s),
  make = (tag, text, cls) => {
    const n = document.createElement(tag);
    if (text !== undefined) n.textContent = text;
    if (cls) n.className = cls;
    return n;
  };
const json = (x) => JSON.stringify(x, null, 2),
  brief = (x) => (typeof x === "string" ? x : JSON.stringify(x)),
  present = (x) => x !== undefined && x !== null;
const append = (parent, ...nodes) => nodes.forEach((n) => parent.append(n));
const actions = r.operator_actions || [],
  executions = r.executions || [],
  events = r.events || [];
const state = Object.entries(r.state_events || {}).flatMap(([name, rows]) =>
  rows.map((value) => ({ name, value }))
);
const sources = {};
function source(i) {
  return i.answers == null
    ? "unanswered"
    : i.response_source === "timeout"
    ? "timeout"
    : i.executor?.kind || "unrecorded";
}
r.items.forEach((i) => {
  const s = source(i);
  sources[s] = (sources[s] || 0) + 1;
});
$("#identity").textContent = `${r.status} · ${r.id} · Created ${
  r.created_at || "time unrecorded"
}`;
$("#summary").textContent =
  `${participants.length} participants · ${steps.length} steps · ${r.items.length} assignments | ` +
  Object.entries(r.counts)
    .map(([k, v]) => `${v} ${k}`)
    .join(" · ") +
  ` | ${sources.timeout || 0} timeout defaults · ${
    executions.length
  } execution records · ${actions.length} interventions`;
const dialog = $("dialog");
$("#close").onclick = () => dialog.close();
function open(title) {
  $("#detail-title").textContent = title;
  $("#detail").replaceChildren();
  dialog.showModal();
  return $("#detail");
}
function block(parent, title, value, expanded = false) {
  if (!present(value)) return;
  const d = make("details");
  d.open = expanded;
  append(d, make("summary", title), make("pre", json(value)));
  parent.append(d);
}
function prose(parent, text, cls) {
  parent.append(make("p", text, cls));
}
function form(parent, title, survey) {
  if (!survey) return;
  const d = make("details");
  append(d, make("summary", title));
  for (const q of survey.questions || []) {
    const n = make("div", undefined, "question");
    append(
      n,
      make("strong", `${q.question_name} · ${q.question_type}`),
      make("p", q.question_text)
    );
    if (q.question_options)
      append(
        n,
        make("p", "Options: " + q.question_options.map(brief).join(" / "))
      );
    d.append(n);
  }
  block(d, "Full saved form", survey);
  parent.append(d);
}
function inspectItem(i) {
  const body = open(
    `${i.step_name || "Unrecorded step"} / ${
      i.participant_id || "Unrecorded participant"
    }`
  );
  prose(
    body,
    `${i.status} · ${source(i)} · ${i.executor?.kind || "executor unrecorded"}`
  );
  block(body, "Accepted answers", i.answers, true);
  if (i.answers == null) prose(body, "No accepted answers.");
  prose(
    body,
    `Opened ${i.opened_at || "—"} · Completed ${i.completed_at || "—"}`,
    "muted"
  );
  form(body, "Frozen work-item form", i.rendered?.survey);
  block(
    body,
    "Frozen state and history",
    i.rendered
      ? Object.fromEntries(
          Object.entries(i.rendered).filter(([k]) => k !== "survey")
        )
      : null
  );
  block(body, "Observation attached to submission", i.submission_observation);
  block(body, "All recorded displays", i.observations);
  block(body, "Deadline and expiry", {
    deadline: i.deadline ?? null,
    expiry_action: i.expiry_action ?? null,
  });
  const related = executions.filter(
    (e) => e.work_item_id && e.work_item_id === i.id
  );
  related.forEach((e, index) => execution(body, e, index));
  block(
    body,
    "Work-item events",
    events.filter(
      (e) => e.payload?.work_item_id && e.payload.work_item_id === i.id
    )
  );
  block(body, "Full saved work item", i);
}
function execution(body, e, index) {
  const accepted = e.receipt?.accepted;
  const label =
    accepted === true
      ? "Accepted"
      : accepted === false
      ? "Rejected"
      : "Unsettled";
  const d = make("details");
  append(
    d,
    make(
      "summary",
      `${label} execution ${index + 1} · ${
        e.response?.evidence?.source || "source unrecorded"
      }`
    )
  );
  prose(
    d,
    `Execution ${
      e.id || "ID unrecorded"
    }. A rejected response did not supply the accepted answers.`
  );
  form(d, "Claim-time form", e.request?.survey);
  block(d, "Saved request", e.request);
  block(d, "Saved response and model calls", e.response, true);
  block(d, "Receipt", e.receipt);
  block(d, "Complete execution", e);
  body.append(d);
}
let mode = "Assignments";
const viewNames = [
  "Assignments",
  "Executions",
  "Events",
  "State journal",
  "Interventions",
  "Run metadata",
];
viewNames.forEach((name) => {
  const b = make("button", name);
  b.onclick = () => {
    mode = name;
    $("#search").value = "";
    render();
  };
  $("nav").append(b);
});
const stepIndex = new Map(steps.map((s, i) => [s.name, i]));
// Incomplete or future-format records remain inspectable instead of disappearing.
const unknown = r.items.filter((i) => !stepIndex.has(i.step_name));
if (unknown.length)
  steps.push({
    name: "Unrecorded step",
    after: [],
    settled_after: [],
    unknown: true,
  });
for (const i of r.items) {
  const p = i.participant_id || "Unrecorded participant";
  if (!participants.includes(p)) participants.push(p);
}
function matches(value) {
  return json(value).toLowerCase().includes($("#search").value.toLowerCase());
}
function render() {
  [...$("nav").children].forEach((b) =>
    b.setAttribute("aria-pressed", String(b.textContent === mode))
  );
  $("#matrix-wrap").hidden = mode !== "Assignments";
  $("#ledger").hidden = mode === "Assignments";
  if (mode === "Assignments") matrix();
  else ledger();
}
function matrix() {
  const head = $("#matrix thead"),
    body = $("#matrix tbody");
  head.replaceChildren();
  body.replaceChildren();
  const h = make("tr");
  h.append(make("th", "Protocol step / dependencies"));
  participants.forEach((p) => h.append(make("th", p)));
  head.append(h);
  for (const [index, s] of steps.entries()) {
    const items = s.unknown
      ? unknown
      : r.items.filter((i) => i.step_name === s.name);
    if (
      !matches({
        step: s.name,
        items: items.map((i) => ({
          participant: i.participant_id,
          status: i.status,
          source: source(i),
          answers: i.answers,
        })),
      })
    )
      continue;
    const tr = make("tr");
    tr.dataset.step = index;
    const label = make("th");
    label.scope = "row";
    append(
      label,
      make(
        "span",
        `${String(index + 1).padStart(2, "0")}  ${s.name}`,
        "step-name"
      )
    );
    const deps = make("div", undefined, "deps");
    for (const [key, word] of [
      ["after", "after"],
      ["settled_after", "settled"],
    ]) {
      if (s[key].length) {
        deps.append(make("span", word + " "));
        s[key].forEach((name) => {
          const b = make(
            "button",
            String((stepIndex.get(name) ?? -1) + 1).padStart(2, "0")
          );
          b.title = name;
          b.onclick = () => {
            const row = document.querySelector(
              `tr[data-step="${stepIndex.get(name)}"]`
            );
            if (row) {
              document
                .querySelectorAll(".highlight")
                .forEach((n) => n.classList.remove("highlight"));
              row.classList.add("highlight");
              row.scrollIntoView({ block: "nearest" });
            }
          };
          deps.append(b);
        });
      }
    }
    label.append(deps);
    tr.append(label);
    for (const p of participants) {
      const td = make("td");
      const assigned = items.filter(
        (i) => (i.participant_id || "Unrecorded participant") === p
      );
      if (!assigned.length) append(td, make("span", "—", "not-assigned"));
      assigned.forEach((i) => {
        const b = make(
          "button",
          undefined,
          `item ${i.status} ${source(i) === "timeout" ? "timeout" : ""}`
        );
        b.setAttribute(
          "aria-label",
          `${s.name}, ${p}, ${i.status}, ${source(i)}`
        );
        append(
          b,
          make(
            "span",
            i.answers == null
              ? "No accepted answer"
              : Object.entries(i.answers)
                  .map(([k, v]) => `${k}: ${brief(v)}`)
                  .join("; "),
            "answer"
          ),
          make(
            "small",
            `${i.status} · ${source(i)}${
              executions.some(
                (e) =>
                  e.work_item_id &&
                  e.work_item_id === i.id &&
                  e.receipt?.accepted === true &&
                  e.response?.evidence?.source === "scripted_test"
              )
                ? " · scripted test"
                : ""
            }`
          )
        );
        b.onclick = () => inspectItem(i);
        td.append(b);
      });
      tr.append(td);
    }
    body.append(tr);
  }
  $("#view-note").textContent =
    "Steps follow saved protocol order, not completion time. Lines show prerequisites; dashed lines wait for settlement. — means no saved assignment. Select a cell for evidence.";
  $("#matrix-wrap").scrollTop = 0;
  requestAnimationFrame(draw);
}
function draw() {
  if (mode !== "Assignments") return;
  const svg = $("#connections"),
    wrap = $("#matrix-wrap");
  svg.replaceChildren();
  // The old SVG must not keep the scroll region tall after filtering rows.
  svg.setAttribute("height", $("#matrix").offsetHeight);
  const rows = new Map(
    [...$("#matrix tbody").children].map((n) => [Number(n.dataset.step), n])
  );
  const y = (n) =>
    n.getBoundingClientRect().top -
    wrap.getBoundingClientRect().top +
    wrap.scrollTop +
    n.offsetHeight / 2;
  const ns = "http://www.w3.org/2000/svg";
  for (const [index, row] of rows) {
    for (const [kind, cls] of [
      ["after", ""],
      ["settled_after", " settled"],
    ])
      for (const name of steps[index][kind]) {
        const from = stepIndex.get(name);
        if (!rows.has(from)) continue;
        const a = y(rows.get(from)),
          b = y(row),
          x = 8 + (from % 5) * 6;
        const path = document.createElementNS(ns, "path");
        path.setAttribute(
          "d",
          `M 53 ${a} H ${x} V ${b} H 53 l -4 -3 m 4 3 l -4 3`
        );
        path.setAttribute("class", "edge" + cls);
        svg.append(path);
      }
    const dot = document.createElementNS(ns, "circle");
    dot.setAttribute("cx", 53);
    dot.setAttribute("cy", y(row));
    dot.setAttribute("r", 2.5);
    dot.setAttribute("class", "node");
    svg.append(dot);
  }
}
function ledger() {
  const head = $("#ledger thead"),
    body = $("#ledger tbody");
  head.replaceChildren();
  body.replaceChildren();
  let rows, headers;
  if (mode === "Executions") {
    headers = ["Receipt", "Step / participant", "Source / outcome", "Created"];
    rows = executions.map((e, index) => {
      const i = r.items.find((i) => i.id && i.id === e.work_item_id);
      return {
        value: e,
        cells: [
          e.receipt?.accepted === true
            ? "Accepted"
            : e.receipt?.accepted === false
            ? "Rejected"
            : "Unsettled",
          `${i?.step_name || "—"} / ${i?.participant_id || "—"}`,
          `${e.response?.evidence?.source || "unrecorded"} / ${
            e.response?.outcome || "pending"
          }`,
          e.created_at || "—",
        ],
        inspect: () => {
          const b = open(`Execution ${e.id || index + 1}`);
          execution(b, e, index);
          b.querySelector("details").open = true;
        },
      };
    });
  } else if (mode === "Events") {
    headers = ["Sequence", "Time", "Kind", "Payload"];
    rows = events.map((e) => ({
      value: e,
      cells: [e.sequence, e.created_at, e.kind, brief(e.payload)],
    }));
  } else if (mode === "State journal") {
    headers = ["State", "Version", "Kind", "Time / execution"];
    rows = state.map(({ name, value: e }) => ({
      value: e,
      cells: [
        name,
        e.version,
        e.kind,
        `${e.timestamp || "—"} / ${e.execution_id || "—"}`,
      ],
    }));
  } else if (mode === "Interventions") {
    headers = ["Action", "Time", "Reason", "Record"];
    rows = actions.map((e) => ({
      value: e,
      cells: [
        e.action || e.kind || e.request?.action || "—",
        e.created_at || "—",
        e.reason || e.request?.reason || "—",
        e.id || "—",
      ],
    }));
  } else {
    headers = ["Field", "Saved value"];
    rows = Object.entries(r)
      .filter(
        ([k]) =>
          ![
            "items",
            "events",
            "executions",
            "state_events",
            "operator_actions",
          ].includes(k)
      )
      .map(([k, v]) => ({ value: v, cells: [k, brief(v)] }));
  }
  const h = make("tr");
  headers.forEach((t) => h.append(make("th", t)));
  head.append(h);
  let shown = 0;
  for (const row of rows) {
    if (!matches(row)) continue;
    shown++;
    const tr = make("tr");
    row.cells.forEach((v, index) => {
      const td = make("td");
      if (index === 0) {
        const b = make("button", String(v ?? "—"));
        b.onclick =
          row.inspect ||
          (() => {
            const p = open(`${mode} / ${row.cells[0] ?? "record"}`);
            p.append(make("pre", json(row.value)));
          });
        td.append(b);
      } else td.append(make("div", String(v ?? "—"), "preview"));
      tr.append(td);
    });
    body.append(tr);
  }
  $(
    "#view-note"
  ).textContent = `${shown} of ${rows.length} saved records. Select the first column for the complete record. Timestamps retain the saved timezone; journal versions are local to each state.`;
  if (!shown) {
    const tr = make("tr"),
      td = make("td", "No matching saved records.", "empty");
    td.colSpan = headers.length;
    tr.append(td);
    body.append(tr);
  }
}
$("#search").addEventListener("input", render);
new ResizeObserver(draw).observe($("#matrix"));
render();
</script></body></html>"""
