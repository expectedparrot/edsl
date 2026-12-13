"use strict";
const $ = (id) => document.getElementById(id);
const esc = (value) =>
  String(value ?? "").replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[
        c
      ])
  );
const pretty = (x) => esc(JSON.stringify(x, null, 2));
const pre = (x) => "<pre>" + pretty(x) + "</pre>";
const human = (x) =>
  String(x || "")
    .replaceAll("_", " ")
    .replace(/^./, (c) => c.toUpperCase());
const label = (x) => '<div class="label">' + esc(x) + "</div>";
const hint = (x) => '<p class="muted">' + esc(x) + "</p>";
const tag = (x, cls = "") =>
  '<span class="tag ' + cls + '">' + esc(x) + "</span>";
const details = (title, content) =>
  "<details><summary>" + esc(title) + "</summary>" + content + "</details>";
const options = (items, chosen) =>
  items
    .map(
      (x, i) =>
        '<option value="' +
        i +
        '" ' +
        (i === chosen ? "selected" : "") +
        ">" +
        esc(x) +
        "</option>"
    )
    .join("");
const titles = {
  read: "Read state",
  write: "Transition",
  question: "Question",
  compute: "Compute",
  close: "Close",
};
const icons = {
  read: "↳",
  write: "Δ",
  question: "?",
  compute: "ƒ",
  close: "✓",
};
const own = (o, k) => Object.prototype.hasOwnProperty.call(o, k);
let overview = location.hash.endsWith("/overview");
let expanded = false;
let info,
  paths = [],
  active = 0,
  pos = 0,
  tab = "state",
  timer,
  busy = false;
const path = () => paths[active],
  current = () => path()?.events[pos];
function warn(message = "") {
  $("notice").textContent = message;
  $("notice").hidden = !message;
}
const recording = $("recording")
  ? JSON.parse($("recording").textContent)
  : null;
let selectedRun = 0;
function replayData(payload) {
  if (payload.info) return recording.info;
  if (info.parallel) {
    const choices = payload.people.map((p) => p.answers[info.race.question]);
    const leader = payload.people.findIndex((p) => p.traits.turn === 0);
    const variant = recording.variants.find(
      (v) => v.leader === leader && v.choices.every((c, i) => c === choices[i])
    );
    if (!variant) throw Error("This combination was not recorded.");
    return variant.events;
  }
  return recording.runs[selectedRun].events;
}
function showReport() {
  const { report, runs } = recording;
  if (!report) return;
  const panel = $("report");
  panel.hidden = false;
  panel.innerHTML =
    '<div class="row"><h2>Schedule tests</h2>' +
    tag(
      report.passed + " of " + report.simulations + " passed",
      report.failed ? "warn" : "green"
    ) +
    "</div>" +
    hint(
      report.respondents +
        " respondents · Up to " +
        report.concurrency +
        " concurrent · Seeds " +
        report.seed +
        "–" +
        (report.seed + report.simulations - 1)
    ) +
    '<div class="checks">' +
    Object.entries(report.checks)
      .map(([name, c]) =>
        tag(
          human(name) +
            " · " +
            c.passed +
            " passed · " +
            c.failed +
            " failed" +
            (c.skipped ? " · " + c.skipped + " skipped" : ""),
          c.failed ? "warn" : "green"
        )
      )
      .join("") +
    "</div>" +
    (Object.keys(report.rejections).length
      ? hint(
          "Recorded rejections · " +
            Object.entries(report.rejections)
              .map(([name, n]) => human(name) + " × " + n)
              .join(", ")
        )
      : "") +
    '<div id="cases"></div>';
  const entries = [];
  for (const [index, run] of runs.entries()) {
    for (const [name, failure] of Object.entries(run.violations || {}).sort(
      (a, b) => a[1].event - b[1].event
    ))
      entries.push({
        index,
        position: Math.max(0, failure.event - 1),
        title:
          "Seed " +
          run.seed +
          " · " +
          human(name) +
          " · " +
          (failure.event ? "Event " + failure.event : "Before first event") +
          " · " +
          failure.reason,
      });
  }
  if (entries.length) {
    $("cases").innerHTML =
      '<label>Inspect failure <select id="failure">' +
      options(
        entries.map((c) => c.title),
        0
      ) +
      "</select></label>";
    $("failure").onchange = () => {
      const item = entries[$("failure").selectedIndex];
      selectedRun = item.index;
      simulate(info.people, [], { clear: true, start: item.position });
    };
  } else if (runs.length)
    $("cases").textContent = "Sample replay · Seed " + runs[0].seed;
  if (!runs.length)
    $("cases").textContent =
      "No events recorded. " + JSON.stringify(report.failures[0]);
}
$("export").hidden = !!recording;
$("export").onclick = () => {
  if (!path() || busy) return;
  modal(
    "Export offline HTML",
    hint(
      "The file includes internal state, respondent identifiers, question text and answers. Share only with authorized readers."
    ) +
      hint(
        info.parallel
          ? "All choices and both submission orders are included."
          : "The current path is saved for interactive replay. New answers require the live explorer."
      ) +
      '<button class="primary" id="save">Download HTML</button>'
  );
  $("save").onclick = async () => {
    $("save").disabled = true;
    try {
      const response = await fetch("api", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          example: info.example,
          export: true,
          people: path().people,
          events: path().events,
          position: pos,
        }),
      });
      if (!response.ok)
        throw Error(
          "Could not export this path. Check the local server and trace size."
        );
      if (!response.headers.get("content-type")?.startsWith("text/html"))
        throw Error("Restart ep state explore to enable HTML export.");
      const url = URL.createObjectURL(await response.blob());
      const link = document.createElement("a");
      link.href = url;
      link.download = (info.example || "state-explorer") + ".html";
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 10000);
      $("modal").close();
    } catch (err) {
      $("save").disabled = false;
      $("body").append(err.message);
    }
  };
};

async function api(payload) {
  if (recording) return replayData(payload);
  const response = await fetch("api", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "Request failed");
  return data;
}
// Only time open, unanswered questions. Exclude navigation, hidden tabs,
// request latency and automatic playback from respondent durations.
let stopwatch;
function stopTiming() {
  if (!stopwatch) return;
  const { event, start } = stopwatch;
  event.activeMs = (event.activeMs || 0) + performance.now() - start;
  stopwatch = null;
}
function startTiming() {
  stopTiming();
  const event = current();
  if (
    info?.timed &&
    !busy &&
    !recording &&
    !overview &&
    !document.hidden &&
    !$("modal").open &&
    expanded &&
    !timer &&
    !path()?.playingBack &&
    event?.kind === "question" &&
    !own(event, "answer")
  )
    stopwatch = { event, start: performance.now() };
}
document.addEventListener("visibilitychange", startTiming);
$("modal").addEventListener("close", startTiming);
function modal(title, html) {
  stopTiming();
  pause();
  $("dialogtitle").textContent = title;
  $("body").innerHTML = html;
  $("modal").showModal();
}
function pause() {
  clearInterval(timer);
  timer = null;
}
function walk(i, animate = false) {
  path().playingBack = info.mode === "survey" && i < path().events.length - 1;
  expanded = true;
  pause();
  warn();
  pos = Math.max(0, Math.min(i, path().events.length - 1));
  draw(animate);
}
function play() {
  if (timer) {
    pause();
    draw();
    return;
  }
  expanded = true;
  if (pos === path().events.length - 1) pos = 0;
  path().playingBack = info.mode === "survey";
  timer = setInterval(() => {
    if (pos < path().events.length - 1) pos++;
    if (pos === path().events.length - 1) {
      pause();
      if (path().playingBack && !canRunScript()) expanded = false;
      path().playingBack = false;
    }
    draw();
  }, intervalMs());
  draw();
}
function lock(value) {
  if (value) stopTiming();
  busy = value;
  for (const id of ["examples", "setup", "reset", "play", "definition"])
    $(id).disabled = value;
  $("layout").disabled = value || !path();
  $("speed").disabled = value || !path();
  $("grid").inert = value || !path();
  $("scrubber").inert = value || !path();
  document.querySelector(".history").inert = value || !path();
  for (const id of ["back", "step"]) $(id).disabled = value || !path();
}
async function load(example) {
  lock(true);
  pause();
  warn();
  clearTimeout(sequenceTimer);
  $("connector").hidden = true;
  $("visual").hidden = true;
  $("scrubber").hidden = true;
  paths = [];
  active = 0;
  tab = "state";
  $("flow").dataset.source = "";
  $("events").dataset.path = "";
  try {
    info = await api({ info: true, example });
    $("mode").textContent = {
      machine: "Machine sandbox",
      survey: "Interactive survey",
      replay: "Read-only replay",
    }[info.mode];
    if (recording) {
      $("mode").textContent = info.parallel
        ? "Offline simulation"
        : "Offline replay";
      showReport();
      if (recording.report) overview = true;
    }
    $("marketGuide").hidden = !info.auctionCases;
    $("marketActions").hidden = !!recording;
    if (info.auctionCases)
      $("marketCase").innerHTML = options(
        info.auctionCases.map((x) => human(x.replaceAll("-", " "))),
        0
      );
    $("pondGuide").hidden = !info.scripts;
    $("goodsRules").hidden = !isGoods();
    $("pondRules").hidden = !isPond();
    $("pondActions").hidden = !!recording;
    if (info.scripts)
      $("harvestPlan").innerHTML = options(
        info.scripts.map(
          (k) =>
            ({
              "no-punishment": "No punishment",
              targeted: "Targeted points",
              "mutual-losses": "Mutual losses",
              fractional: "Fractional points",
              sustainable: "Sustainable · 2 each",
              regrowth: "Regrowth · 5 each",
              depletion: "Depletion · 20 each",
              "unequal-rationing": "Unequal rationing",
              "no-extraction": "No harvest",
            }[k])
        ),
        info.scripts.indexOf(info.defaultScript)
      );
    $("cascadeGuide").hidden = info.template !== "information-cascade";
    $("cascadeActions").hidden = !!recording;
    $("cascadeLive").hidden = !!recording;
    $("setup").hidden =
      !!recording || !!info.template || info.mode !== "survey";
    $("layout").hidden = info.mode !== "survey";
    $("exchange").hidden = info.mode !== "survey";
    $("visibility").hidden = info.mode === "machine";
    if (info.mode === "survey") tab = "exchange";
    $("examples").hidden = !info.examples;
    $("title").textContent = info.examples ? "" : info.title;
    if (info.examples) {
      $("examples").innerHTML = options(
        info.examples.map((x) =>
          x === "public_goods_punishment"
            ? "Public Goods with Punishment"
            : x.split("_").map(human).join(" ")
        ),
        info.examples.indexOf(info.example)
      );
    }
    $("race").hidden = $("lesson").hidden = !info.parallel;
    if (info.parallel) {
      info.race ??= { question: "slot", command: "hold" };
      $("setup").hidden = $("layout").hidden = true;
    }
    setOverview(overview);
    lock(false);
    if (recording && !recording.runs.length) return;
    await reset();
  } catch (e) {
    lock(false);
    warn(e.message);
  }
}
async function simulate(
  people,
  commands,
  { auto = false, fork = false, clear = false, start, submitted } = {}
) {
  if (busy) return;
  pause();
  lock(true);
  warn();
  $("play").disabled = true;
  $("play").textContent = "Running…";
  try {
    if (info.timed && auto) {
      people = structuredClone(people);
      const pending = path().events.at(-1);
      // A partly manual interview completed by the script uses a sample duration.
      if (pending.kind === "question" && !own(pending, "answer"))
        delete people[pending.person].elapsed_seconds;
      for (const p of people)
        if (p.elapsed_seconds == null && p.script_seconds != null) {
          p.elapsed_seconds = p.script_seconds;
          p.simulated = true;
        }
    }
    const events = await api({ example: info.example, people, commands, auto });
    if (!events.length) throw new Error("Supply at least one participant.");
    $("events").dataset.path = "";
    if (clear) paths = [];
    if (!paths.length || fork) active = paths.length;
    // Keep the next interview's reads and writes off the timeline until opened.
    const boundary =
      submitted === undefined
        ? -1
        : events.findIndex((e) => e.person > submitted);
    const pending = boundary < 0 ? null : events.splice(boundary);
    const last = events.at(-1);
    expanded =
      submitted !== undefined &&
      last.person === submitted &&
      last.kind === "question" &&
      !own(last, "answer");
    paths[active] = { events, people, commands, pending };
    if (info.auctionCases) expanded = true;
    if (info.mode === "survey") tab = "exchange";
    pos = start ?? (info.mode === "replay" ? 0 : events.length - 1);
    if (recording && !info.parallel) {
      pos = start ?? recording.runs[selectedRun].position;
      expanded = true;
      path().playingBack = true;
    }
    if (info.parallel) {
      if (people === info.people) raceControls(events);
      pos =
        events.findIndex(
          (x) => x.kind === "write" && x.label === info.race.command
        ) - 1;
    }
    if (auto && events.length > 1) play();
  } catch (e) {
    warn(e.message);
    if (!paths.length) {
      $("card").innerHTML = hint(
        "Check the participant traits and scenarios, then try again."
      );
      $("flow").innerHTML = "";
      $("detail").innerHTML = "";
      $("inspector").innerHTML = "";
      $("events").innerHTML = "";
    }
  } finally {
    lock(false);
    if (paths.length) draw(submitted !== undefined);
    else {
      $("play").disabled = true;
      $("play").textContent = "▶ Play";
    }
  }
}
function reset() {
  return simulate(info.people, [], { clear: true });
}
function flowItem(x, i, selected) {
  return (
    '<button data-index="' +
    i +
    '" class="' +
    (selected ? "active" : "") +
    '"><span class="mark ' +
    esc(x.kind) +
    '">' +
    (icons[x.kind] || "·") +
    "</span><span><small>" +
    esc(titles[x.kind] || x.kind) +
    "</small><b>" +
    esc(human(x.label)) +
    "</b></span></button>"
  );
}
function flow(e) {
  const list = info.flow.length ? info.flow : path().events;
  $("flowTitle").textContent = info.flow.length
    ? "Survey flow"
    : "State events";
  $("count").textContent = list.length + " steps";
  const index = info.flow.length ? e.idx : pos;
  const root = $("flow");
  if (
    root.dataset.total !== String(list.length) ||
    root.dataset.source !== info.title ||
    !info.flow.length
  ) {
    root.innerHTML = list.map((x, i) => flowItem(x, i, index === i)).join("");
    root.dataset.total = list.length;
    root.dataset.source = info.title;
  }
  for (const b of root.children)
    b.classList.toggle("active", Number(b.dataset.index) === index);
  root.onclick = (event) => {
    const button = event.target.closest("button");
    if (!button) return;
    const n = Number(button.dataset.index);
    if (!info.flow.length) return walk(n);
    const j = info.auctionCases
      ? pos - e.idx + n
      : path().events.findIndex((x) => x.idx === n && x.person === e.person);
    if (j >= 0 && j < path().events.length) return walk(j);
    modal(
      human(list[n].label),
      hint("This step has not run for this participant.") + pre(list[n])
    );
  };
  const match = root.querySelector(".active");
  if (match) reveal(root, match, false);
}
function reveal(container, node, horizontal) {
  const a = container.getBoundingClientRect(),
    b = node.getBoundingClientRect();
  if (horizontal) {
    if (b.right > a.right || b.left < a.left)
      container.scrollLeft += b.left - a.left - a.width / 2 + b.width / 2;
  } else if (b.bottom > a.bottom || b.top < a.top)
    container.scrollTop +=
      b.top - a.top - Math.max(0, (a.height - b.height) / 2);
}
function fields(data) {
  if (!data || !Object.keys(data).length) return hint("No values here yet.");
  return Object.entries(data)
    .map(([k, v]) => {
      const content =
        Array.isArray(v) && v.every((x) => typeof x !== "object")
          ? v.map((x) => '<span class="pill">' + esc(x) + "</span>").join("") ||
            hint("Empty list")
          : v && typeof v === "object"
          ? Object.entries(v)
              .map(([key, x]) => details(key, pre(x)))
              .join("") || hint("Empty")
          : "<p>" + esc(JSON.stringify(v)) + "</p>";
      return (
        '<div class="field"><div class="mono">' +
        esc(k) +
        "</div>" +
        content +
        "</div>"
      );
    })
    .join("");
}
function diff(a = {}, b = {}) {
  const changes = [];
  function visit(left, right, name) {
    if (JSON.stringify(left) === JSON.stringify(right)) return;
    if (
      left &&
      right &&
      typeof left === "object" &&
      typeof right === "object" &&
      !Array.isArray(left) &&
      !Array.isArray(right)
    ) {
      for (const k of new Set([...Object.keys(left), ...Object.keys(right)]))
        visit(left[k], right[k], name ? name + "." + k : k);
    } else
      changes.push(
        '<div class="field"><b>' +
          esc(name) +
          '</b><div class="mono"><del>' +
          pretty(left ?? null) +
          "</del> → <ins>" +
          pretty(right ?? null) +
          "</ins></div></div>"
      );
  }
  visit(a, b, "");
  return changes.join("") || hint("No fields changed.");
}
// Match references in authored templates, independently of the values returned.
// A reference in a conditional expression need not have been evaluated.
function references(template) {
  const values = Array.isArray(template) ? template : [template];
  const refs = new Set();
  for (const text of values) {
    if (typeof text !== "string") continue;
    for (const [expr] of text.matchAll(/{{[\s\S]*?}}|{%[\s\S]*?%}/g)) {
      const normalized = expr.replace(/\[['"](\w+)['"]\]/g, ".$1");
      for (const m of normalized.matchAll(
        /\bshared_state\.(\w+)(?:\.(\w+))?|\b(\w+)\.answer\b/g
      ))
        refs.add(
          m[3] ? m[3] + ".answer" : [m[1], m[2]].filter(Boolean).join(".")
        );
    }
  }
  return [...refs];
}
function inputSources(value) {
  if (!value || typeof value !== "object") return [];
  if (value.$answer) return [value.$answer + ".answer"];
  if (Array.isArray(value.$current)) return [value.$current.join(".")];
  return Object.values(value).flatMap(inputSources);
}
function transferValue(key, value) {
  const text =
    typeof value === "string" && value !== "" ? value : JSON.stringify(value);
  if (text?.length > 70) return details(key, pre(value));
  return (
    '<div class="transferValue"><span>' +
    esc(key) +
    "</span><b>" +
    esc(text) +
    "</b></div>"
  );
}
function transferRow(direction, title, body, index) {
  return (
    '<div class="transfer ' +
    direction +
    '"><button data-event="' +
    index +
    '" title="Inspect event ' +
    (index + 1) +
    '"><span aria-hidden="true">' +
    { send: "→", receive: "←", use: "ƒ", ask: "?" }[direction] +
    "</span>" +
    esc(title) +
    "</button>" +
    body +
    "</div>"
  );
}
function exchange(e) {
  const { events } = path();
  const entries = [];
  for (let i = 0; i <= pos; i++)
    if (events[i].person === e.person) entries.push(i);
  // Group all commands and reads between successive respondent answers.
  const groups = [[]];
  const latestRead = new Map();
  const referencedFields = new Map();
  for (const i of entries) {
    const x = events[i],
      d = info.flow[x.idx].detail;
    const group = groups.at(-1);
    if (x.kind === "question" || x.kind === "compute") {
      const fields = [
        ["question_text", x.kind === "compute" ? x.label : "Question text"],
        ["question_options", "Choices"],
      ];
      const lines = [];
      for (const [field, destination] of fields) {
        const refs = references(d[field]);
        for (const ref of refs) {
          const target = ref.split(".")[0];
          latestRead.get(target)?.add(ref);
        }
        if (refs.length)
          lines.push(
            '<div class="mapping">' +
              esc(refs.join(", ")) +
              " <b>→ " +
              esc(destination) +
              "</b></div>"
          );
      }
      if (x.kind === "compute") {
        lines.push(transferValue(x.label, x.answer));
        if (own(x, "next"))
          lines.push(
            '<div class="route">↳ ' +
              esc(
                x.next ? "Next question · " + human(x.next) : "Interview ends"
              ) +
              "</div>"
          );
      }
      if (lines.length)
        group.push({
          index: i,
          html: transferRow(
            x.kind === "compute" ? "use" : "ask",
            x.kind === "compute" ? "Survey calculation" : human(x.label),
            lines.join(""),
            i
          ),
        });
      if (x.kind === "question" && i !== pos) groups.push([]);
    } else {
      if (x.kind === "read") {
        const fields = new Set();
        latestRead.set(d.target, fields);
        referencedFields.set(i, fields);
      }
      group.push({ index: i });
    }
  }
  function render({ index: i, html }) {
    if (html) return html;
    const x = events[i],
      d = info.flow[x.idx].detail;
    if (x.kind === "write") {
      const inputs = [],
        context = [];
      for (const [k, v] of Object.entries(x.inputs || {})) {
        const sources = inputSources(d.inputs?.[k]);
        const row = transferValue(
          (sources.length ? sources.join(", ") + " → " : "") + k,
          v
        );
        (sources.some((s) => s.endsWith(".answer")) ? inputs : context).push(
          row
        );
      }
      const body =
        '<div class="command">' +
        esc(x.label) +
        tag(x.status, x.status === "rejected" ? "warn" : "green") +
        "</div>" +
        inputs.join("") +
        (inputs.length && context.length
          ? details("Other inputs (" + context.length + ")", context.join(""))
          : context.join("")) +
        (x.reason ? hint(x.reason) : "") +
        details("Internal changes · v" + x.version, diff(x.before, x.state));
      return transferRow("send", "Survey → " + d.target, body, i);
    }
    const rows = Object.entries(x.view || {});
    const used = referencedFields.get(i);
    const referenced = ([key]) =>
      used.has(d.target) || used.has(d.target + "." + key);
    const main = rows.filter(referenced),
      rest = rows.filter((row) => !referenced(row));
    const values = (items) =>
      items.map(([k, v]) => transferValue(k, v)).join("");
    const body = main.length
      ? values(main) +
        (rest.length
          ? details(rest.length + " more returned fields", values(rest))
          : "")
      : values(rows) || hint("Empty view");
    return transferRow(
      "receive",
      d.target + " → Survey · v" + x.version,
      body,
      i
    );
  }
  const recent = groups.pop();
  const older = groups.flat();
  return (
    '<div class="exchange">' +
    label("Data flow · " + respondent(e.person)) +
    (recent.length
      ? recent.map(render).join("")
      : hint("No state exchange at this step.")) +
    (older.length
      ? details(
          "Earlier steps for " + respondent(e.person),
          older.map(render).join("")
        )
      : "") +
    "</div>"
  );
}

// Visual summaries are derived only from the selected state snapshot.
function metricGrid(entries) {
  return (
    '<div class="metrics">' +
    entries
      .map(
        ([name, value]) =>
          "<div><small>" +
          esc(name) +
          "</small><strong>" +
          esc(value ?? "—") +
          "</strong></div>"
      )
      .join("") +
    "</div>"
  );
}
function bars(rows) {
  const max = rows.reduce(
    (m, [, n]) => (Number.isFinite(n) ? Math.max(m, Math.abs(n)) : m),
    1
  );
  return (
    '<div class="bars">' +
    rows
      .map(([name, n, limit]) => {
        const fraction = Number.isFinite(n)
          ? Math.min(1, Math.abs(n) / (limit > 0 ? limit : max))
          : 0;
        return (
          "<div><span>" +
          esc(name) +
          '</span><div class="track"><i class="' +
          (n < 0 ? "negative" : "") +
          '" style="width:' +
          fraction * 100 +
          '%"></i></div><b>' +
          esc(n) +
          (limit != null ? " / " + esc(limit) : "") +
          "</b></div>"
        );
      })
      .join("") +
    "</div>"
  );
}
function histogram(durations) {
  const times = Object.values(durations).sort((a, b) => a - b);
  const count = times.length,
    mid = Math.floor(count / 2);
  const mean = times.reduce((a, b) => a + b, 0) / count;
  const median = (times[mid] + times[Math.floor((count - 1) / 2)]) / 2;
  const metrics = metricGrid([
    ["Finished", count],
    ["Mean", count ? mean.toFixed(1) + " s" : null],
    ["Median", count ? median.toFixed(1) + " s" : null],
  ]);
  if (!count)
    return metrics + hint("The first completion will start the histogram.");
  const width = Math.max(1, Math.ceil(times.at(-1) / 7));
  const bins = Array(8).fill(0);
  for (const n of times) bins[Math.floor(n / width)]++;
  const peak = Math.max(...bins);
  return (
    metrics +
    '<div class="histogram" aria-label="Completion times in seconds">' +
    bins
      .map((n, i) => {
        const tooltip =
          i * width +
          " to under " +
          (i + 1) * width +
          " seconds · " +
          n +
          " completed";
        return (
          '<div title="' +
          tooltip +
          '" aria-label="' +
          tooltip +
          '"><b>' +
          (n || "") +
          '</b><i style="height:' +
          (n / peak) * 36 +
          'px"></i><small>' +
          i * width +
          "s</small></div>"
        );
      })
      .join("") +
    "</div>"
  );
}
function urnChip(value) {
  if (!value) return '<span class="urnBlank">—</span>';
  return (
    '<span class="urnChip ' +
    (value === "Red" ? "red" : "blue") +
    '">' +
    esc(value) +
    "</span>"
  );
}
function auctionChart(e) {
  const s = e.state,
    prices = s.trades.map((t) => t.price);
  function book(side, name) {
    const rows = s.orders
      .filter((x) => x.status === "open" && x.side === side)
      .sort(
        (a, b) =>
          (side === "buy" ? b.price - a.price : a.price - b.price) ||
          a.time - b.time
      );
    return (
      '<div class="quotes ' +
      side +
      '"><strong>' +
      name +
      "</strong>" +
      (rows
        .map(
          (x) =>
            "<div><span>" +
            esc(x.id) +
            "</span><b>" +
            esc(x.price) +
            "</b></div>"
        )
        .join("") || hint("Empty")) +
      "</div>"
    );
  }
  const cap = info.machines[e.machine].constants.max_price;
  const pts = prices.map((p, i) => [
    prices.length === 1 ? 150 : 26 + (i * 250) / (prices.length - 1),
    104 - (p * 82) / cap,
  ]);
  const plot = prices.length
    ? '<svg class="tape" viewBox="0 0 300 128" role="img" aria-label="Trade prices ' +
      esc(prices.join(", ")) +
      '">' +
      [22, 63, 104]
        .map(
          (y) =>
            '<path d="M12 ' +
            y +
            'H288" stroke="#d5e4e7" stroke-dasharray="3 4"/>'
        )
        .join("") +
      '<polyline points="' +
      pts.map((p) => p.join(",")).join(" ") +
      '" fill="none" stroke="#008678" stroke-width="2.5"/>' +
      pts
        .map(
          ([x, y], i) =>
            '<circle cx="' +
            x +
            '" cy="' +
            y +
            '" r="4" fill="#008678"/><text x="' +
            x +
            '" y="' +
            (y - 8) +
            '">' +
            esc(prices[i]) +
            '</text><text x="' +
            x +
            '" y="122">#' +
            (i + 1) +
            "</text>"
        )
        .join("") +
      "</svg>"
    : hint("A trade prints when a bid meets an ask.");
  return (
    '<div class="row"><b>' +
    (e.complete ? "Market closed" : "Order book") +
    "</b>" +
    tag(prices.length + (prices.length === 1 ? " trade" : " trades"), "green") +
    "</div>" +
    '<div class="books">' +
    book("buy", "Bids ↓") +
    book("sell", "Asks ↑") +
    "</div>" +
    label("Execution price · tokens") +
    plot +
    s.trades
      .map(
        (t, i) =>
          '<div class="tradeRow"><span>#' +
          (i + 1) +
          " · " +
          esc(t.maker_order) +
          " + " +
          esc(t.taker_order) +
          "</span><b>" +
          esc(t.price) +
          "</b></div>"
      )
      .join("") +
    (prices.length ? hint("Resting order shown first.") : "")
  );
}
function auctionQuestion(e) {
  const v = e.view,
    name = respondent(e.person);
  return (
    "<h3>" +
    esc(name) +
    " · " +
    (path().people[e.person].traits.role === "buyer" ? "Bid" : "Ask") +
    "</h3>" +
    metricGrid([
      ["Cash", v.your_cash],
      ["Units", v.your_inventory],
      ["Value / cost", e.private_value],
      ["Actions left", v.actions_left],
    ]) +
    hint(v.your_result) +
    (v.your_order.length ? transferValue("Open order", v.your_order) : "") +
    details("Full instructions", "<p>" + esc(e.text) + "</p>")
  );
}
function auctionInput(e) {
  const a = e.answer || {},
    max = info.machines[e.machine].constants.max_price;
  return (
    '<div class="orderForm"><label>Action<select id="orderAction">' +
    e.options
      .map(
        (x) =>
          "<option " +
          (x === a.action ? "selected" : "") +
          ">" +
          esc(x) +
          "</option>"
      )
      .join("") +
    "</select></label>" +
    '<label>Limit price<input type="number" step="any" min="0" max="' +
    max +
    '" id="orderPrice" value="' +
    esc(a.price ?? 50) +
    '" required></label></div><p class="muted" id="matchPreview"></p>'
  );
}
function bindOrder(e) {
  const action = $("orderAction"),
    price = $("orderPrice");
  function refresh() {
    const post = action.value === "Post",
      buy = path().people[e.person].traits.role === "buyer";
    price.disabled = !post;
    $("submit").disabled = post && !price.validity.valid;
    $("submit").textContent = post
      ? buy
        ? "Submit bid"
        : "Submit ask"
      : action.value === "Cancel"
      ? "Cancel open order"
      : "Finish trading";
    const quotes = buy ? e.view.asks : e.view.bids;
    const best = quotes[0],
      cross =
        best &&
        (buy
          ? price.valueAsNumber >= best.price
          : price.valueAsNumber <= best.price);
    $("matchPreview").textContent = !post
      ? "No price required."
      : !price.validity.valid
      ? "Enter a price from 0 to " + price.max + "."
      : cross
      ? "Crosses " + best.id + " at " + best.price + " if accepted."
      : "Would rest on the book if accepted.";
  }
  action.onchange = price.oninput = refresh;
  refresh();
}
function auctionHistory() {
  return path()
    .events.slice(0, pos + (current().kind === "write" ? 1 : 0))
    .filter((x) => x.kind === "write")
    .map((x) => ({
      trader: x.person,
      action: x.inputs.action,
      price: x.inputs.price,
    }));
}
function auctionAct(cmd) {
  const commands = auctionHistory();
  commands.push(cmd);
  return simulate(info.people, commands, {
    fork:
      pos < path().events.length - 1 &&
      (current().kind !== "read" || pos + 2 < path().events.length),
  });
}
function auctionCards(e, html) {
  const s = e.state;
  const traders = info.people
    .map((p, i) => {
      const name = respondent(i),
        done = s.done[name];
      return (
        '<div class="person ' +
        (done ? "done" : i === e.person ? "expanded" : "ready") +
        '"><button class="personTitle" data-person="' +
        i +
        '" ' +
        (done || recording ? "disabled" : "") +
        '><span class="identity"><strong>' +
        esc(name) +
        '</strong><small class="action">' +
        (done
          ? "Finished"
          : s.actions[name] +
            " of " +
            info.machines[e.machine].constants.action_limit +
            " actions") +
        "</small></span></button></div>"
      );
    })
    .join("");
  const previous = path()
    .events.slice(0, pos + 1)
    .findLast((x) => x.kind === "write");
  const results = e.complete
    ? '<h3>Final accounts</h3><table class="urnTable"><thead><tr><th>Trader</th><th>Cash</th><th>Units</th><th>Payoff</th></tr></thead><tbody>' +
      Object.entries(s.accounts)
        .map(
          ([name, a]) =>
            "<tr><th>" +
            esc(name) +
            "</th><td>" +
            esc(a.cash) +
            "</td><td>" +
            esc(a.inventory) +
            "</td><td>" +
            esc(e.payoffs[name]) +
            "</td></tr>"
        )
        .join("") +
      "</tbody></table>" +
      label("Matched traders") +
      s.trades
        .map(
          (t) =>
            '<div class="tradeRow"><span>' +
            esc(t.seller) +
            " → " +
            esc(t.buyer) +
            "</span><b>" +
            esc(t.price) +
            "</b></div>"
        )
        .join("")
    : (previous && e.kind === "question"
        ? hint(
            "Last action · " +
              respondent(previous.person) +
              " · " +
              previous.reason
          )
        : "") + html;
  $("card").innerHTML =
    '<div class="head"><h2>Traders</h2><small role="status">' +
    (e.complete ? "Settled" : recording ? "Replay" : "Choose who acts next") +
    '</small></div><div class="traders">' +
    traders +
    '</div><section class="orderPanel">' +
    results +
    "</section>";
  for (const button of $("card").querySelectorAll(".personTitle:enabled"))
    button.onclick = () =>
      auctionAct({ trader: Number(button.dataset.person) });
}

function isGoods() {
  return info.template === "public-goods-punishment";
}
function goodsChart(e) {
  const s = e.state,
    c = info.machines[e.machine].constants;
  const settled = !!e.feedback,
    points = Object.keys(s.contributions).length > 0;
  const gifts = settled ? s.last_contributions : s.contributions;
  const pot = sumMap(gifts),
    share = (pot * c.multiplier) / c.roster.length;
  const total = sumMap(s.cumulative);
  const heading = settled
    ? "Round " + (s.round - 1) + " settled"
    : "Round " +
      s.round +
      " · " +
      s.sealed +
      " of 4 " +
      (points ? "allocations" : "contributions") +
      " sealed";
  let out = '<div class="row"><b>' + heading + "</b></div>";
  if (points || settled) {
    out +=
      '<div class="poolMath"><span>' +
      qty(pot) +
      " pooled</span> → <span>" +
      qty(pot * c.multiplier) +
      " shared</span> → <b>" +
      qty(share) +
      " each</b></div>";
    out +=
      '<table class="urnTable"><thead><tr><th>Player</th><th>Gave</th><th>Kept</th><th>Before points</th></tr></thead><tbody>' +
      c.roster
        .map(
          (k) =>
            "<tr><th>" +
            esc(k) +
            "</th><td>" +
            qty(gifts[k]) +
            "</td><td>" +
            qty(c.endowment - gifts[k]) +
            "</td><td>" +
            qty(c.endowment - gifts[k] + share) +
            "</td></tr>"
        )
        .join("") +
      "</tbody></table>";
  } else out += hint("All four contributions will be revealed together.");
  if (settled) {
    const edges = [];
    for (const [sender, alloc] of Object.entries(s.last_punishments)) {
      for (const [target, n] of Object.entries(alloc))
        if (n > 0)
          edges.push(
            '<div class="penaltyEdge"><span>' +
              esc(sender) +
              "<b>−" +
              qty(n * c.point_cost) +
              "</b></span><small>" +
              qty(n) +
              (n === 1 ? " point" : " points") +
              " →</small><span>" +
              esc(target) +
              "<b>−" +
              qty(n * c.point_damage) +
              "</b></span></div>"
          );
    }
    out +=
      label("Sender cost → recipient loss") +
      (edges.join("") || hint("No points assigned."));
    out +=
      '<table class="urnTable"><thead><tr><th>Player</th><th>Round payoff</th><th>Running total</th></tr></thead><tbody>' +
      c.roster
        .map(
          (k) =>
            "<tr><th>" +
            esc(k) +
            "</th><td>" +
            qty(s.last_payoffs[k]) +
            "</td><td>" +
            qty(s.cumulative[k]) +
            "</td></tr>"
        )
        .join("") +
      "</tbody></table>" +
      details(
        "Individual feedback",
        e.feedback
          .map(
            (text, i) =>
              "<p><b>Player " + (i + 1) + "</b> " + esc(text) + "</p>"
          )
          .join("")
      );
  }
  if (s.round > 1)
    out +=
      '<div class="poolMath">Group earnings so far <b>' +
      qty(total) +
      " tokens</b></div>";
  return out;
}
function goodsInput(e) {
  const c = info.machines[e.machine].constants;
  if (e.label === "contribution")
    return (
      '<div class="harvest"><label for="value">Tokens to contribute</label><input type="number" step="any" min="0" max="' +
      c.endowment +
      '" id="value" value="' +
      esc(e.answer ?? 0) +
      '"><input id="catchSlider" type="range" min="0" max="' +
      c.endowment +
      '" aria-label="Contribution" value="' +
      esc(e.answer ?? 0) +
      '"></div><p id="kept"></p>'
    );
  return (
    '<div id="allocations">' +
    e.options
      .map(
        (k) =>
          '<label class="allocation"><span>' +
          esc(k) +
          " · gave " +
          qty(e.view.contributions[k]) +
          '</span><input type="number" step="0.5" min="0" max="' +
          c.budget +
          '" aria-label="Points for ' +
          esc(k) +
          '" data-target="' +
          esc(k) +
          '" value="' +
          esc(e.answer?.[k] ?? 0) +
          '"><strong></strong></label>'
      )
      .join("") +
    '<p aria-live="polite" id="pointCost"></p></div>'
  );
}
function pointInputs() {
  return Array.from($("allocations").querySelectorAll("input"));
}
function bindGoods(e) {
  const c = info.machines[e.machine].constants;
  if ($("kept")) {
    const preview = () => {
      const v = $("value").valueAsNumber;
      $("submit").disabled = !(v >= 0 && v <= c.endowment);
      $("kept").textContent = $("submit").disabled
        ? "Choose 0 to " + c.endowment + " tokens."
        : "You keep " +
          qty(c.endowment - v) +
          " tokens before the shared return.";
    };
    for (const id of ["value", "catchSlider"])
      $(id).addEventListener("input", preview);
    preview();
  }
  if (!$("allocations")) return;
  const update = () => {
    let total = 0,
      valid = true;
    for (const el of pointInputs()) {
      const n = el.valueAsNumber;
      valid = valid && n >= 0 && n <= c.budget;
      el.nextElementSibling.textContent =
        n > 0 ? "−" + qty(n * c.point_damage) + " tokens" : "No loss";
      total += n;
    }
    $("submit").disabled = !valid || total > c.budget;
    $("pointCost").textContent = $("submit").disabled
      ? "Use nonnegative points, up to " + c.budget + " in total."
      : "Your cost · " +
        qty(total * c.point_cost) +
        " tokens · " +
        qty(c.budget - total) +
        " points unused";
  };
  $("allocations").oninput = update;
  update();
}

function isPond() {
  return info.template === "common-pool-resource";
}
const qty = (x) => String(Math.round(x * 100) / 100);
const sumMap = (map) => Object.values(map).reduce((n, x) => n + x, 0);
function pondChart(e) {
  const s = e.state,
    c = info.machines[e.machine].constants;
  const caught = sumMap(s.last_allocations);
  const remaining = Math.max(0, s.last_stock - caught);
  const round = s.round - 1;
  // Disperse successive fish over the whole pond, including sparse populations.
  const fish = Array.from({ length: Math.ceil(s.stock) }, (_, i) => {
    const cell = (i * 17) % 40;
    const x = 20 + 37 * (cell % 8) + 5 * Math.sin(i * 3);
    const y = 18 + 28 * Math.floor(cell / 8) + 5 * Math.cos(i * 4);
    return (
      '<g transform="translate(' +
      x +
      " " +
      y +
      ") scale(" +
      (i % 3 ? -1 : 1) +
      ' 1)" class="' +
      (e.feedback && i >= remaining ? "newFish" : "") +
      '"><g class="swimmer" style="animation-delay:-' +
      (i % 11) * 0.36 +
      's"><path fill="' +
      (i % 4 ? "#ffcd6c" : "#fff3cb") +
      '" d="M-7 0 Q-1 -9 10 0 Q-1 9 -7 0 L-12 5 Q-10 0 -12 -5Z"/><circle cx="5" cy="-1" r="1.1" fill="#173e48"/></g></g>'
    );
  }).join("");
  const water =
    '<svg class="pond" viewBox="0 0 300 150" role="img" aria-label="Stock ' +
    qty(s.stock) +
    '"><path fill="#ffffff0e" d="M0 42Q80 0 160 40T300 20V0H0Z"/><path fill="#063e5238" d="M0 110Q70 80 160 118T300 95V150H0Z"/>' +
    fish +
    '<g fill="#91bd71"><path d="M0 0H30A21 21 0 0 1 19 16L8 6 12 21A21 21 0 0 1 0 20Z"/><circle cx="36" cy="3" r="9"/><circle cx="298" cy="144" r="17"/><circle cx="277" cy="149" r="9"/></g></svg>';
  const history = path()
    .events.slice(0, pos + 1)
    .filter((x) => x.feedback);
  const ledger = history
    .map((x) => {
      const a = x.state,
        take = sumMap(a.last_allocations);
      return (
        '<div class="pondLedger"><b>R' +
        (a.round - 1) +
        "</b><span>" +
        qty(a.last_stock) +
        " − " +
        qty(take) +
        " caught + " +
        qty(a.stock - a.last_stock + take) +
        " growth</span><strong>" +
        qty(a.stock) +
        "</strong></div>"
      );
    })
    .join("");
  const status = e.complete
    ? "Final stock"
    : "Round " +
      s.round +
      " · " +
      s.sealed +
      " of " +
      c.roster.length +
      " sealed";
  return (
    '<div class="row"><b>' +
    status +
    "</b><b>" +
    qty(s.stock) +
    " / " +
    c.capacity +
    "</b></div>" +
    water +
    ledger +
    (!round
      ? hint("The catch is settled when all four requests are in.")
      : '<table class="urnTable"><thead><tr><th>Round ' +
        round +
        "</th><th>Asked</th><th>Caught</th><th>Total tokens</th></tr></thead><tbody>" +
        c.roster
          .map(
            (k) =>
              "<tr><th>" +
              esc(k) +
              "</th><td>" +
              qty(s.last_requests[k]) +
              "</td><td>" +
              qty(s.last_allocations[k]) +
              "</td><td>" +
              qty(s.cumulative[k]) +
              "</td></tr>"
          )
          .join("") +
        "</tbody></table>" +
        details(
          "Round " + round + " feedback",
          history
            .at(-1)
            .feedback.map(
              (v, i) => "<p><b>Player " + (i + 1) + "</b> " + esc(v) + "</p>"
            )
            .join("")
        ))
  );
}
function pondCompare(a, b) {
  const metrics = [
    ["Stock left", a.stock, b.stock],
    ["Total tokens", sumMap(a.cumulative), sumMap(b.cumulative)],
    ...Object.keys(a.cumulative).map((k) => [
      k + " tokens",
      a.cumulative[k],
      b.cumulative[k],
    ]),
  ];
  return (
    '<table class="urnTable"><thead><tr><th>Outcome</th><th>Selected path</th><th>Current path</th></tr></thead><tbody>' +
    metrics
      .map(
        ([name, x, y]) =>
          "<tr><th>" +
          esc(name) +
          "</th><td>" +
          qty(x) +
          "</td><td>" +
          qty(y) +
          "</td></tr>"
      )
      .join("") +
    "</tbody></table>"
  );
}

function cascadeChart(e) {
  const s = e.state;
  const predictions = Object.values(s.decisions);
  const correct = predictions.filter((x) => x === s.truth).length;
  const rows = info.people
    .map((_, i) => {
      const key = String(i + 1);

      return (
        '<tr class="' +
        (!s.closed && i === predictions.length ? "upNext" : "") +
        '"><th>' +
        key +
        "</th>" +
        (s.closed ? "<td>" + urnChip(s.signals[key]) + "</td>" : "") +
        "<td>" +
        urnChip(s.decisions[key]) +
        "</td>" +
        (s.closed ? "<td>" + esc(s.payoffs[key]) + "</td>" : "") +
        "</tr>"
      );
    })
    .join("");
  const summary = s.closed
    ? "<strong>Urn " +
      urnChip(s.truth) +
      " · " +
      correct +
      " of " +
      info.people.length +
      " correct</strong>"
    : "<strong>Public predictions</strong>" +
      hint("The urn stays hidden until everyone has chosen.");
  const table =
    '<table class="urnTable"><thead><tr><th>Player</th>' +
    (s.closed ? "<th>Signal</th>" : "") +
    "<th>Prediction</th>" +
    (s.closed ? "<th>Tokens</th>" : "") +
    "</tr></thead><tbody>" +
    rows +
    "</tbody></table>";
  if (!s.closed) return summary + table;
  const changed = Object.keys(s.decisions).filter(
    (k) => s.signals[k] !== s.decisions[k]
  );
  return (
    summary +
    table +
    hint(
      changed.length
        ? "Predictions differed from private signals for " +
            (changed.length === 1 ? "player " : "players ") +
            changed.join(", ") +
            "."
        : "Everyone followed their private signal."
    ) +
    details(
      "Individual feedback",
      e.feedback
        .map(
          (text, i) => "<p><b>Player " + (i + 1) + "</b> " + esc(text) + "</p>"
        )
        .join("")
    )
  );
}
function compareCascade(a, b) {
  const row = (s, k) =>
    "<td>" +
    urnChip(s.decisions[k]) +
    "</td><td>" +
    esc(s.payoffs[k]) +
    "</td>";
  const total = (s) => Object.values(s.payoffs).reduce((sum, x) => sum + x, 0);
  return (
    "<p>Same draws · Urn " +
    urnChip(b.truth) +
    "</p>" +
    '<table class="urnTable"><thead><tr><th>Player</th><th>Signal</th><th colspan="2">Selected path</th><th colspan="2">Current path</th></tr>' +
    "<tr><th></th><th></th><th>Choice</th><th>Tokens</th><th>Choice</th><th>Tokens</th></tr></thead><tbody>" +
    Object.keys(b.signals)
      .map(
        (k) =>
          '<tr class="' +
          (a.decisions[k] !== b.decisions[k] ? "upNext" : "") +
          '"><th>' +
          esc(k) +
          "</th><td>" +
          urnChip(b.signals[k]) +
          "</td>" +
          row(a, k) +
          row(b, k) +
          "</tr>"
      )
      .join("") +
    '<tr><th colspan="3">Total tokens</th><th>' +
    total(a) +
    "</th><th></th><th>" +
    total(b) +
    "</th></tr></tbody></table>" +
    hint("Highlighted rows show players who changed their predictions.")
  );
}
function cascadeQuestion(e) {
  const prior = e.view.prior_predictions;
  return (
    '<h3>Which urn was selected?</h3><div class="urnPrivate">Your private signal ' +
    urnChip(e.view.private_signal) +
    "</div>" +
    label("Earlier predictions") +
    (prior.length
      ? prior.map((p) => urnChip(p.prediction)).join(" ")
      : hint("You are first.")) +
    details("Full question", "<p>" + esc(e.text) + "</p>")
  );
}

function visualSummary(state = {}, constants = {}) {
  const s = state || {},
    c = constants || {};
  const map = (v) => v && typeof v === "object" && !Array.isArray(v);
  const count = (items, key) => items.filter((v) => v === key).length;
  if (
    map(s.durations) &&
    Object.values(s.durations).every((n) => Number.isFinite(n) && n >= 0)
  )
    return histogram(s.durations);
  if (Array.isArray(c.slots) && map(s.bookings)) {
    return (
      '<div class="slots">' +
      c.slots
        .map((slot) => {
          const booking = Object.values(s.bookings).find(
            (x) => x?.slot === slot && ["held", "confirmed"].includes(x.status)
          );
          const status = booking?.status || "available";
          return (
            '<div class="' +
            status +
            '"><strong>' +
            esc(slot) +
            "</strong><span>" +
            human(status) +
            "</span><small>" +
            esc(booking?.respondent_id ?? "Free") +
            "</small></div>"
          );
        })
        .join("") +
      "</div>"
    );
  }
  if (Number.isFinite(s.total) && c.goal > 0 && map(s.pledges)) {
    return (
      metricGrid([
        ["Raised", "$" + s.total],
        ["Goal", "$" + c.goal],
        ["Donors", Object.values(s.pledges).filter((n) => n > 0).length],
      ]) + bars([["Funding", s.total, c.goal]])
    );
  }
  if (map(s.auction?.bids) && Array.isArray(c.bidders)) {
    const a = s.auction;
    return (
      metricGrid([
        ["Bids in", Object.keys(a.bids).length + " / " + c.bidders.length],
        ["Clearing price", a.price],
        ["Revenue", a.seller_cash],
      ]) +
      bars(
        c.bidders
          .flatMap((id) =>
            Array.isArray(a.bids[id])
              ? a.bids[id].map((n, i) => [
                  id + (a.allocations?.[id] > i ? " ✓" : ""),
                  n,
                ])
              : []
          )
          .sort((a, b) => b[1] - a[1])
      )
    );
  }
  if (map(s.admissions) && map(c.limits))
    return bars(
      Object.entries(c.limits).map(([k, n]) => [
        k,
        count(Object.values(s.admissions), k),
        n,
      ])
    );
  if (map(s.votes) && Array.isArray(c.activities))
    return bars(c.activities.map((k) => [k, count(Object.values(s.votes), k)]));
  if (map(s.assignments) && Array.isArray(c.arms))
    return bars(
      c.arms.map((k) => [
        k,
        count(
          Object.values(s.assignments).map((x) => x?.arm),
          k
        ),
      ])
    );
  if (map(s.members) && Array.isArray(c.teams))
    return c.teams
      .map((team) => {
        const people = Object.entries(s.members).filter(
          ([, p]) => p?.team === team
        );
        return (
          '<div class="team"><strong>' +
          esc(team) +
          "</strong>" +
          (people.map(([k, p]) => tag(k + " · " + p.role, "green")).join("") ||
            hint("No members")) +
          "</div>"
        );
      })
      .join("");
  if (Number.isFinite(c.stake) && own(s, "offer") && own(s, "decision")) {
    const amount = s.decision === "reject" ? 0 : s.offer;
    return (
      metricGrid([
        ["Stake", "$" + c.stake],
        ["Offer", s.offer == null ? null : "$" + s.offer],
        ["Decision", s.decision || "Pending"],
      ]) +
      (amount == null
        ? ""
        : bars([
            [
              s.proposer || "Proposer",
              s.decision === "reject" ? 0 : c.stake - amount,
              c.stake,
            ],
            [s.responder || "Responder", amount, c.stake],
          ]))
    );
  }
  if (Number.isFinite(s.stock) && c.initial_stock > 0)
    return (
      bars([["Stock", s.stock, c.initial_stock]]) +
      metricGrid([
        ["Revenue", s.seller_cash],
        ["Orders", s.version],
      ])
    );
  // Unknown schemas still expose scalar values, collection sizes and numeric maps.
  const entries = Object.entries(s);
  const numeric = entries.find(
    ([, v]) =>
      map(v) && Object.keys(v).length && Object.values(v).every(Number.isFinite)
  );
  const summary = metricGrid(
    entries
      .filter(([k]) => k !== numeric?.[0])
      .slice(0, 6)
      .map(([k, v]) => [
        human(k),
        v && typeof v === "object" ? Object.keys(v).length + " items" : v,
      ])
  );
  return (
    summary +
    (numeric
      ? label(human(numeric[0])) +
        bars(
          Object.entries(numeric[1]).map(([k, v]) => [
            k,
            Math.round(v * 100) / 100,
          ])
        )
      : "")
  );
}
function visibility(e, read) {
  const compact = (data) =>
    Object.entries(data || {})
      .map(([key, value]) => transferValue(key, value))
      .join("");
  const displayed =
    info.mode === "replay"
      ? read?.observed || []
      : e.kind === "question"
      ? [e]
      : [];
  const rendered = displayed
    .map(
      (q) =>
        '<div class="shown">' +
        esc(q.text) +
        (q.options?.length ? compact({ choices: q.options }) : "") +
        "</div>"
    )
    .join("");
  return (
    '<div class="visibility">' +
    label("1 · Machine state · v" + (e.version ?? "—")) +
    (e.state
      ? details("Inspect internal fields", compact(e.state))
      : hint("No state yet.")) +
    label("2 · Returned to the survey") +
    (read
      ? hint(
          "Last read at v" +
            read.version +
            (read.version !== e.version ? " · State has since advanced" : "")
        ) + compact(read.view)
      : hint("No read for this respondent yet.")) +
    label(
      info.mode === "replay"
        ? "3 · Recorded questions using this read"
        : "3 · Displayed at this step"
    ) +
    (rendered || hint("No respondent question at this step.")) +
    "</div>"
  );
}

function chessBoard(s, interactive) {
  const glyphs = "kqrbnp",
    names = ["king", "queen", "rook", "bishop", "knight", "pawn"];
  const cells = s.fen
    .split(" ")[0]
    .replaceAll("/", "")
    .replace(/[1-8]/g, (n) => ".".repeat(+n));
  const last = [s.last_move.slice(0, 2), s.last_move.slice(2, 4)];
  const history = s.moves
    .map((move, i) => (i % 2 ? "" : 1 + i / 2 + ". ") + move)
    .join(" ");
  return (
    '<div class="chessStatus">' +
    esc(s.result || s.side + " to move" + (s.check ? " · In check" : "")) +
    "</div>" +
    '<div class="chessBoard" aria-label="Chessboard, White at bottom">' +
    Array.from(cells, (c, i) => {
      const x = i % 8,
        y = Math.floor(i / 8),
        square = "abcdefgh"[x] + (8 - y);
      const kind = glyphs.indexOf(c.toLowerCase()),
        white = c !== c.toLowerCase();
      const piece = kind < 0 ? "" : (white ? "White " : "Black ") + names[kind];
      return (
        '<button type="button" data-square="' +
        square +
        '" aria-label="' +
        square +
        " " +
        piece +
        '" class="' +
        ((x + y) % 2 ? "dark " : "light ") +
        (white ? "ivory " : "") +
        (last.includes(square) ? "recent" : "") +
        '" ' +
        (interactive ? "" : "disabled") +
        ">" +
        (x === 0 ? "<small>" + (8 - y) + "</small>" : "") +
        (y === 7 ? '<small class="file">' + "abcdefgh"[x] + "</small>" : "") +
        (kind < 0 ? "" : String.fromCodePoint(0x265a + kind)) +
        "</button>"
      );
    }).join("") +
    "</div>" +
    '<div class="scoreSheet">' +
    esc(history || "Starting position") +
    "</div>"
  );
}
function bindChess(e) {
  const select = $("chessMove");
  if (!select || overview) return;
  let from = "";
  const squares = $("visual").querySelectorAll("[data-square]");
  function mark() {
    for (const b of squares) {
      const sq = b.dataset.square;
      b.classList.toggle("origin", sq === from);
      b.classList.toggle(
        "destination",
        !!from && e.options.some((m) => m.startsWith(from + sq))
      );
      b.classList.toggle(
        "chosen",
        !!select.value && select.value.slice(2, 4) === sq
      );
    }
    $("submit").disabled = !select.value;
  }
  select.onchange = () => {
    from = select.value.slice(0, 2);
    mark();
  };
  for (const b of squares)
    b.onclick = () => {
      const sq = b.dataset.square;
      const moves = from
        ? e.options.filter((m) => m.startsWith(from + sq))
        : [];
      if (moves.length > 1) {
        modal(
          "Promote pawn",
          moves
            .map(
              (m) =>
                '<button data-promotion="' +
                esc(m) +
                '">' +
                { q: "Queen", r: "Rook", b: "Bishop", n: "Knight" }[m[4]] +
                "</button>"
            )
            .join(" ")
        );
        for (const choice of $("body").querySelectorAll("[data-promotion]"))
          choice.onclick = () => {
            select.value = choice.dataset.promotion;
            $("modal").close();
            mark();
          };
        return;
      }
      select.value = moves[0] || "";
      if (!moves.length)
        from = from !== sq && e.options.some((m) => m.startsWith(sq)) ? sq : "";
      mark();
    };
  select.onchange();
}

function inspect(e) {
  for (const id of ["visibility", "exchange", "state", "view", "diff"])
    $(id).classList.toggle("active", tab === id);
  $("version").textContent = e.version == null ? "" : "v" + e.version;
  const m = info.machines[e.machine];
  const history = path()
    .events.slice(0, pos + 1)
    .reverse();
  const write = history.find(
    (x) =>
      x.before != null &&
      x.kind !== "read" &&
      x.machine === e.machine &&
      JSON.stringify(x.scope) === JSON.stringify(e.scope)
  );
  const read = history.find(
    (x) =>
      x.kind === "read" &&
      x.machine === e.machine &&
      x.execution === e.execution &&
      x.person === e.person &&
      JSON.stringify(x.scope) === JSON.stringify(e.scope)
  );
  let html = m
    ? '<div class="row"><b>' +
      esc(m.name) +
      "</b>" +
      (e.complete == null
        ? ""
        : tag(
            e.complete ? "Complete" : "In progress",
            e.complete ? "green" : ""
          )) +
      "</div>" +
      hint("Scope · " + JSON.stringify(e.scope))
    : "";
  const visual = $("visual");
  const chess =
    m?.name === "ChessGame" &&
    typeof e.state?.fen === "string" &&
    typeof e.state.last_move === "string" &&
    Array.isArray(e.state.moves);
  visual.classList.toggle("chess", !!chess);
  const cascade = info.template === "information-cascade";
  visual.classList.toggle("cascade", cascade);
  visual.classList.toggle("fishery", !!info.scripts || !!info.auctionCases);
  const chart = info.auctionCases
    ? auctionChart(e)
    : isGoods()
    ? goodsChart(e)
    : isPond()
    ? pondChart(e)
    : cascade
    ? cascadeChart(e)
    : chess
    ? chessBoard(e.state, !!$("chessMove") && !overview)
    : m && e.state
    ? visualSummary(e.state, m.constants)
    : "";
  visual.hidden = !chart;
  const content = chart
    ? (info.auctionCases
        ? label("Public market")
        : isGoods()
        ? label("Public goods")
        : isPond()
        ? label("Shared pond")
        : cascade
        ? label(e.complete ? "Results" : "Information cascade")
        : label(m.name + " · Internal")) + chart
    : "";
  if (visual.contentKey !== content) {
    const previous = Array.from(
      visual.querySelectorAll(".track i"),
      (bar) => bar.style.width
    );
    visual.innerHTML = content;
    visual.contentKey = content;
    if (
      visual.machine === e.machine &&
      visual.scope === JSON.stringify(e.scope) &&
      !matchMedia("(prefers-reduced-motion: reduce)").matches
    ) {
      visual.querySelectorAll(".track i").forEach((bar, i) => {
        if (previous[i] && bar.style.width !== previous[i])
          bar.animate([{ width: previous[i] }, { width: bar.style.width }], {
            duration: 300,
            easing: "ease-out",
          });
      });
    }
    visual.machine = e.machine;
    visual.scope = JSON.stringify(e.scope);
  }
  if (chess) {
    bindChess(e);
    const sheet = visual.querySelector(".scoreSheet");
    sheet.scrollTop = sheet.scrollHeight;
  }
  if (tab === "visibility") html = visibility(e, read);
  if (tab === "state") html += fields(e.state);
  if (tab === "view")
    html += read
      ? label("Observed at v" + read.version) + fields(read.view)
      : hint("No view read yet for this participant.");
  if (tab === "diff")
    html += write
      ? label("Last write · " + write.label) + diff(write.before, write.state)
      : hint("No recorded change yet.");
  const panel = $("inspector");
  panel.innerHTML = tab === "exchange" ? exchange(e) : html;
  panel.scrollTop = 0;
  panel.onclick = (event) => {
    const button = event.target.closest("button[data-event]");
    if (button) walk(Number(button.dataset.event));
  };
}
function questionSource(e) {
  const d = info.flow[e.idx].detail;
  const refs = references(d.question_options);
  const text =
    info.timed && !e.text.includes("\n\n") ? [] : references(d.question_text);
  const previous = path().events[pos - 1];
  const route =
    previous?.person === e.person &&
    previous?.kind === "compute" &&
    previous.next === e.label &&
    info.flow[previous.idx].rules?.length
      ? '<button class="sourceLink">After ' +
        esc(previous.label) +
        " = " +
        esc(previous.answer) +
        " ↗</button>"
      : "";
  return (
    route +
    [
      [text, "Question text"],
      [refs, "Choices"],
    ]
      .filter(([r]) => r.length)
      .map(
        ([r, name]) =>
          '<button class="sourceLink">' +
          esc(name + " from " + r.join(", ")) +
          " ↗</button>"
      )
      .join("")
  );
}
function input(e) {
  if (info.auctionCases) return auctionInput(e);
  if (isGoods()) return goodsInput(e);
  if (isPond())
    return (
      '<div class="harvest"><label for="value">Your request</label><input id="value" type="number" min="0" max="20" step="any" value="' +
      esc(e.answer ?? 2) +
      '"><input type="range" aria-label="Harvest request" id="catchSlider" min="0" max="20" value="' +
      esc(e.answer ?? 2) +
      '"></div>'
    );
  if (info.machines[e.machine]?.name === "ChessGame" && e.label === "move")
    return (
      '<label style="display:block;margin-top:14px">Pick a piece and destination on the board, or select a move. <select id="chessMove"><option value="">Choose move</option>' +
      e.options
        .map(
          (m) =>
            "<option " +
            (m === e.answer ? "selected " : "") +
            'value="' +
            esc(m) +
            '">' +
            esc(m) +
            "</option>"
        )
        .join("") +
      "</select></label>"
    );
  const multi = e.type === "checkbox";
  const selected = own(e, "answer") ? e.answer : undefined;
  if (
    Array.isArray(e.options) &&
    [
      "multiple_choice",
      "linear_scale",
      "yes_no",
      "dropdown",
      "checkbox",
      "likert_five",
    ].includes(e.type)
  ) {
    return (
      '<div class="choices">' +
      e.options
        .map(
          (v, i) =>
            '<label class="choice"><input type="' +
            (multi ? "checkbox" : "radio") +
            '" name="value" value="' +
            i +
            '" ' +
            ((multi ? selected?.includes(v) : selected === v)
              ? "checked"
              : "") +
            ">" +
            esc(typeof v === "object" ? JSON.stringify(v) : v) +
            "</label>"
        )
        .join("") +
      "</div>"
    );
  }
  const simple = ["free_text", "numerical"].includes(e.type);
  return (
    (simple
      ? ""
      : hint("Enter a JSON answer.") + (e.options ? pre(e.options) : "")) +
    '<textarea aria-label="Answer" id="value" placeholder="Your answer">' +
    (selected === undefined ? "" : simple ? esc(selected) : pretty(selected)) +
    "</textarea>"
  );
}
function submit(e) {
  if (info.auctionCases)
    return auctionAct({
      trader: e.person,
      action: $("orderAction").value,
      price: $("orderPrice").disabled ? 0 : $("orderPrice").valueAsNumber,
    });
  let value;
  if ($("allocations"))
    value = Object.fromEntries(
      pointInputs().map((el) => [el.dataset.target, el.valueAsNumber])
    );
  else if ($("chessMove")) value = $("chessMove").value;
  else if ($("value"))
    value =
      e.type === "free_text" ? $("value").value : JSON.parse($("value").value);
  else {
    const values = Array.from(
      document.querySelectorAll(".choice input:checked"),
      (x) => e.options[Number(x.value)]
    );
    if (!values.length && e.type !== "checkbox")
      throw Error("Choose an option first.");
    value = e.type === "checkbox" ? values : values[0];
  }
  const people = structuredClone(path().people);
  if (pos < path().events.length - 1 || own(e, "answer"))
    for (const p of people) p.answers = {};
  for (const p of people) p.answers ??= {};
  for (const prior of path().events.slice(0, pos))
    if (prior.kind === "question")
      people[prior.person].answers[prior.label] = prior.answer;
  if (info.timed) {
    stopTiming();
    // Reviewing a recorded answer preserves its original interview time.
    const person = people[e.person];
    if (!own(e, "answer")) {
      person.elapsed_seconds =
        Math.round((person.elapsed_seconds || 0) * 1000 + (e.activeMs || 0)) /
        1000;
    }
    for (const future of people.slice(e.person + 1)) {
      delete future.elapsed_seconds;
      delete future.simulated;
    }
  }
  people[e.person].answers[e.label] = value;
  simulate(people, [], {
    submitted: e.person,
    fork: pos < path().events.length - 1 || own(e, "answer"),
  });
}
function machineCard(e) {
  const m = info.machines.machine;
  const commands = [...Object.keys(m.commands), "$close"];
  $("card").innerHTML =
    label("Try a transition") +
    "<h3>" +
    esc(m.name) +
    '</h3><select aria-label="Command" id="cmd">' +
    options(commands, 0) +
    '</select><div id="inputs"></div><label>Current context (JSON)<textarea id="context">' +
    pretty(path().commands[e.person]?.current || {}) +
    '</textarea></label><label>Scope<input id="scope" value="' +
    esc(e.scope) +
    '"></label><button class="primary" id="execute">Execute command</button>';
  function update() {
    const cmd = m.commands[commands[$("cmd").selectedIndex]];
    $("inputs").innerHTML =
      Object.entries(cmd?.inputs || {})
        .map(
          ([k, type]) =>
            "<label>" +
            esc(k) +
            " <small>" +
            esc(type) +
            '</small><input data-param="' +
            esc(k) +
            '" data-type="' +
            esc(type) +
            '" placeholder="Value"></label>'
        )
        .join("") + (cmd?.require ? hint("Requires " + cmd.require) : "");
  }
  $("cmd").onchange = update;
  update();
  $("execute").onclick = () =>
    attempt(() => {
      const inputs = Object.fromEntries(
        Array.from($("inputs").querySelectorAll("input"), (el) => {
          let value = el.value;
          if (el.dataset.type !== "text") {
            try {
              value = JSON.parse(value);
            } catch {}
          }
          return [el.dataset.param, value];
        })
      );
      const commandsBefore = path().commands.slice(0, Math.ceil(pos / 2));
      commandsBefore.push({
        command: commands[$("cmd").selectedIndex],
        inputs,
        current: JSON.parse($("context").value),
        scope: $("scope").value,
      });
      simulate(null, commandsBefore, { fork: pos < path().events.length - 1 });
    });
}
function attempt(fn) {
  try {
    fn();
  } catch (e) {
    warn(e.message);
  }
}
function respondent(i) {
  const { traits = {}, name } = path().people[i];
  const id =
    traits.respondent_id ??
    traits.bidder_id ??
    traits.buyer_id ??
    traits.name ??
    name;
  return id == null || id === "" ? "Respondent " + (i + 1) : String(id);
}

function respondentCards(content) {
  const { events, people, pending } = path();
  const roster = $("card");
  const last = events.at(-1);
  const waiting = last.kind === "question" && !own(last, "answer");
  const playing = path().playingBack;
  const next = playing
    ? current().person
    : pending?.[0]?.person ?? (waiting ? last.person : null);
  const interviews = new Map();
  for (const [index, event] of events.entries()) {
    if (playing && index > pos) break;
    if (!interviews.has(event.person))
      interviews.set(event.person, { first: index, questions: [] });
    if (event.kind === "question")
      interviews.get(event.person).questions.push(index);
  }
  const atBoundary =
    playing && events[pos + 1] && events[pos + 1].person !== current().person;
  const finished = recording
    ? new Set(
        events
          .slice(0, pos + 1)
          .filter((x) => x.next === null)
          .map((x) => x.person)
      )
    : null;
  const completed = finished
    ? finished.size
    : interviews.size - Number(playing ? !atBoundary : waiting);
  const ready = next !== null;
  const summary =
    (info.machines[current().machine]?.name === "ChessGame" &&
      current().state.result) ||
    completed + " of " + people.length + " complete";
  roster.innerHTML =
    '<div class="head"><h2>' +
    (info.scripts ? "4 players · 2 rounds" : "Respondents") +
    '</h2><small role="status">' +
    esc(summary) +
    '</small></div><div class="roster">' +
    people
      .map((person, i) => {
        const item = interviews.get(i);
        const open = expanded && current().person === i;
        const done = finished
          ? finished.has(i)
          : item && (i !== next || atBoundary);
        const disabled = !item && i !== next;
        const name = respondent(i);
        const role = person.traits?.role;
        const title = info.scripts
          ? name + " · Round " + person.round
          : name === "Respondent " + (i + 1)
          ? name
          : "Respondent " + (i + 1) + " · " + name;
        const count =
          item?.questions.filter((j) => own(events[j], "answer")).length || 0;
        const status = disabled
          ? ready && i > next
            ? "Waiting"
            : "Not reached"
          : recording
          ? "Inspect"
          : count
          ? "Resume →"
          : "Start →";
        const note =
          done &&
          (info.template === "information-cascade" ||
            info.machines[current().machine]?.name === "ChessGame") &&
          item?.questions.length
            ? events[item.questions[0]].answer
            : done
            ? count
              ? count + " answer" + (count === 1 ? "" : "s")
              : "No questions asked"
            : null;
        const duration =
          done && info.timed && person.elapsed_seconds != null
            ? Number(person.elapsed_seconds).toFixed(1) +
              " s" +
              (person.simulated ? " (scripted)" : "")
            : null;
        const meta = [role, note, duration].filter(Boolean).join(" · ");
        return (
          '<section class="person ' +
          (done ? "done" : disabled ? "waiting" : "ready") +
          (open ? " expanded" : "") +
          '"><button class="personTitle" data-person="' +
          i +
          '" aria-expanded="' +
          open +
          '" ' +
          (disabled ? "disabled" : "") +
          '><span class="number">' +
          (done ? "✓" : i + 1) +
          '</span><span class="identity"><strong>' +
          esc(title) +
          "</strong>" +
          (meta ? "<small>" + esc(meta) + "</small>" : "") +
          '</span><span class="action">' +
          (open ? "Close ↑" : done ? "Complete · Review" : status) +
          "</span></button>" +
          (open ? '<div class="interview">' + content + "</div>" : "") +
          "</section>"
        );
      })
      .join("") +
    "</div>";
  const list = roster.querySelector(".roster");
  const target =
    list.querySelector(".expanded") ||
    list.querySelector(".ready") ||
    list.querySelector(".done:last-child");
  if (target) reveal(list, target, false);
  for (const button of list.querySelectorAll(".personTitle:enabled")) {
    button.onclick = () => {
      pause();
      const i = Number(button.dataset.person);
      if (expanded && current().person === i) {
        expanded = false;
        draw();
        return;
      }
      if (playing && i === next) return walk(pos);
      if (i === next && pending?.length) {
        const end = pending.findIndex((event) => event.person !== i);
        events.push(...pending.splice(0, end < 0 ? pending.length : end));
        if (!pending.length) path().pending = null;
      }
      const item = interviews.get(i);
      walk(
        i === next ? events.length - 1 : item.questions[0] ?? item.first,
        true
      );
    };
  }
}
function promptText(e) {
  if (info.auctionCases) return auctionQuestion(e);
  if (isGoods())
    return (
      "<h3>" +
      (e.label === "points"
        ? "Assign up to five points"
        : "How much will you contribute?") +
      "</h3>" +
      hint(
        e.label === "points"
          ? "Unused points cost nothing. Each point costs you 1 and deducts 3 from the other player."
          : "You have 10 tokens. The pool doubles and everyone receives an equal share."
      ) +
      details("Full question", "<p>" + esc(e.text) + "</p>")
    );
  if (isPond())
    return (
      "<h3>How much will you request?</h3>" +
      tag(qty(e.view.stock) + " units available", "green") +
      " " +
      hint("Choose between 0 and 20 units.") +
      details("Full question", "<p>" + esc(e.text) + "</p>")
    );
  if (info.template === "information-cascade") return cascadeQuestion(e);
  if (info.machines[e.machine]?.name === "ChessGame" && e.label === "move")
    return "<h3>" + esc(e.text.split(" Position (FEN)")[0]) + "</h3>";
  if (!info.timed) return "<h3>" + esc(e.text) + "</h3>";
  const parts = e.text.split("\n\n");
  const question = parts.pop();
  const summary = parts.length
    ? '<div class="summary">' + esc(parts.join(" ")) + "</div>"
    : "";
  return summary + "<h3>" + esc(question) + "</h3>";
}
function card(e) {
  const m = info.machines[e.machine],
    answered = own(e, "answer");
  $("card").classList.toggle("cards", info.mode === "survey");
  $("detail").hidden = info.mode === "survey" && !expanded;
  if (info.mode === "machine" && !recording) machineCard(e);
  else {
    let html =
      '<div class="row">' +
      label(
        info.mode === "replay"
          ? "Recorded event"
          : e.kind === "question"
          ? "Question"
          : titles[e.kind] || e.kind
      ) +
      tag(
        e.status || human(e.label),
        e.status === "rejected" ? "warn" : "green"
      ) +
      "</div>";
    if (e.kind === "question")
      html +=
        promptText(e) +
        (info.mode === "survey" ? questionSource(e) : "") +
        (recording
          ? (e.options ? fields({ choices: e.options }) : "") +
            (answered
              ? transferValue("Recorded answer", e.answer)
              : hint("No answer recorded."))
          : input(e) +
            '<button id="submit" class="primary">' +
            (answered ? "Try another path" : "Submit answer →") +
            "</button>");
    else {
      html +=
        "<h3>" +
        esc(
          e.kind === "read" ? "Read " + (m?.name || e.label) : human(e.label)
        ) +
        "</h3>";
      if (e.kind === "compute") html += tag(String(e.answer), "green");
      if (e.kind === "read") html += fields(e.view);
      if (e.inputs) html += label("Resolved inputs") + pre(e.inputs);
      if (e.reason) html += tag(e.reason, "warn");
      if (e.observed?.length)
        html += details("Questions using this read", pre(e.observed));
      html +=
        pos < path().events.length - 1
          ? '<button id="next" class="primary">Next event →</button>'
          : hint(
              info.mode === "replay"
                ? "End of recording."
                : "End of the participant list."
            );
    }
    if (info.auctionCases) auctionCards(e, html);
    else if (info.mode === "survey") respondentCards(html);
    else $("card").innerHTML = html;
    for (const link of $("card").querySelectorAll(".sourceLink"))
      link.onclick = () => {
        $("exchange").click();
        $("exchange").scrollIntoView({ block: "nearest" });
      };
    if ($("orderAction")) bindOrder(e);
    if ($("catchSlider")) {
      $("catchSlider").oninput = () =>
        ($("value").value = $("catchSlider").value);
      $("value").oninput = () => ($("catchSlider").value = $("value").value);
    }
    if (isGoods() && $("submit")) bindGoods(e);
    if ($("submit")) $("submit").onclick = () => attempt(() => submit(e));
    if ($("next")) $("next").onclick = () => walk(pos + 1);
  }
  const step = info.flow[e.idx],
    command = e.kind === "write" ? m?.commands[e.command || e.label] : null;
  let body =
    '<div class="row"><h2>' +
    (command ? "Transition inspector" : "Step details") +
    "</h2>" +
    tag(e.timestamp || e.type || e.kind) +
    "</div>";
  if (command) {
    if (command.require)
      body +=
        hint("Requirement") +
        "<code>" +
        esc(command.require) +
        "</code> " +
        (e.passed == null
          ? ""
          : tag(e.passed ? "Passed" : "Failed", e.passed ? "green" : "warn"));
    if (e.outcomes) body += details("Runtime outcomes", pre(e.outcomes));
    body += command.effects
      .map((x, i) => {
        const outcome = e.outcomes?.[i];
        const status = e.status === "rejected" ? null : outcome?.status;
        return (
          '<div class="field mono">' +
          (status
            ? tag(
                human(status),
                status === "passed" || status === "applied" ? "green" : ""
              ) + " "
            : "") +
          esc(x) +
          "</div>"
        );
      })
      .join("");
  }
  if (e.kind === "question" && m) {
    const last = path()
      .events.slice(0, pos)
      .findLast(
        (x) =>
          x.machine === e.machine && x.kind === "write" && x.person === e.person
      );
    if (last)
      body +=
        "<p>" +
        tag(
          human(last.label) + " · " + human(last.status),
          last.status === "rejected" ? "warn" : "green"
        ) +
        " " +
        esc(last.reason) +
        "</p>";
    if (e.view) body += details("Participant view at last read", pre(e.view));
  }
  if (step) {
    if (e.kind === "compute") body += pre(step.detail.question_text);
    if (step.rules?.length)
      body +=
        label("Routing rules") +
        step.rules
          .map(
            (r) =>
              '<div class="field mono">' +
              esc(r.expression) +
              " → " +
              esc(r.next_q === "EndOfSurvey" ? "End" : r.next_q) +
              "</div>"
          )
          .join("");
    if (info.template && e.kind === "question")
      body += details(
        "Rendered question · " + e.step,
        pre({
          question_text: e.text,
          question_options: e.options,
          question_type: e.type,
        })
      );
    else
      body += details(
        (info.template ? "Example source · " : "Source · ") + step.label,
        pre(step.detail)
      );
  }
  if (own(e, "next"))
    body += hint(
      e.next ? "Next question · " + human(e.next) : "Interview ends here."
    );
  if (info.mode === "machine" && e.reason) body += hint(e.reason);
  if (info.mode === "machine" && pos > 0 && e.kind === "read") {
    const prev = path().events[pos - 1];
    body +=
      "<p>" +
      tag(
        human(prev.label) + " · " + human(prev.status),
        prev.status === "rejected" ? "warn" : "green"
      ) +
      " " +
      esc(prev.reason) +
      "</p>" +
      diff(prev.before, prev.state);
  }
  if (!step && !command) body += details("Event data", pre(e));
  $("detail").innerHTML = body;
}
function timeline() {
  const events = path().events,
    root = $("events");
  if (
    root.dataset.path !== String(active) ||
    root.children.length !== events.length ||
    !info.flow.length
  ) {
    root.innerHTML = events
      .map(
        (e, i) =>
          '<button data-id="' +
          i +
          (info.mode === "survey"
            ? '" class="tone' +
              (e.person % 4) +
              (i && events[i - 1].person !== e.person ? " handoff" : "") +
              '"><span class="who">' +
              esc(respondent(e.person)) +
              "</span><small>"
            : '"><small>') +
          String(i + 1).padStart(2, "0") +
          " · " +
          esc(titles[e.kind] || e.kind) +
          "</small><b>" +
          esc(human(e.label)) +
          "</b></button>"
      )
      .join("");
    root.dataset.path = active;
  }
  root.querySelector(".active")?.classList.remove("active");
  root.children[pos].classList.add("active");
  reveal(root, root.children[pos], true);
  root.onclick = (ev) => {
    const b = ev.target.closest("button");
    if (b) walk(Number(b.dataset.id));
  };
  $("counter").textContent = pos + 1 + " / " + events.length;
  const seek = $("seek"),
    event = current();
  $("scrubber").hidden = false;
  seek.max = events.length - 1;
  seek.value = pos;
  seek.disabled = events.length < 2;
  $("begin").disabled = !pos;
  $("end").disabled = pos === events.length - 1;
  const caption =
    pos +
    1 +
    " / " +
    events.length +
    " · " +
    (info.mode === "survey" ? respondent(event.person) + " · " : "") +
    human(event.label);
  $("position").textContent = caption;
  seek.setAttribute("aria-valuetext", caption);
  const jump = $("jump");
  jump.hidden = info.mode !== "survey" || !events.some((x) => x.person > 0);
  if (!jump.hidden) {
    const ids = [...new Set(events.map((x) => x.person))];
    jump.innerHTML = options(
      ids.map((i) => i + 1 + " · " + respondent(i)),
      ids.indexOf(current().person)
    );
    jump.onchange = () =>
      walk(events.findIndex((x) => x.person === ids[jump.selectedIndex]));
  }
  $("branch").innerHTML = options(
    paths.map((_, i) => (i ? "Path " + (i + 1) : "Original")),
    active
  );
  $("compare").disabled = paths.length < 2;
  $("marketCompare").hidden =
    !info.auctionCases ||
    !current().complete ||
    !paths.some((p, i) => i !== active && p.events.at(-1).complete);
  $("pondCompare").hidden =
    !info.scripts || !current().complete || paths.length < 2;
  $("noPoints").hidden = !isGoods() || !current().complete || !!recording;
  $("compareCascade").hidden =
    info.template !== "information-cascade" ||
    !current().complete ||
    paths.length < 2;
}
// Replay only the current exchange. Animation never advances the interview.
let sequenceTimer;
function packetText(key, value) {
  const text =
    Array.isArray(value) && value.every((v) => typeof v !== "object")
      ? value.join(", ")
      : typeof value === "string"
      ? value
      : JSON.stringify(value);
  return key + " = " + (text || JSON.stringify(value));
}
function exchangeStages() {
  const { events } = path();
  const stages = [];
  let first = pos;
  while (first > 0) {
    const prev = events[first - 1];
    if (prev.person === current().person && prev.kind === "question") break;
    first--;
  }
  for (let i = first; i <= pos; i++) {
    if (events[i].person !== current().person) continue;
    const x = events[i],
      d = info.flow[x.idx].detail;
    const add = (kind, text) =>
      stages.push({ kind, text, i, target: d.target, version: x.version });
    if (x.kind === "write") {
      const inputs = Object.entries(x.inputs || {});
      const answers = inputs.filter(([k]) =>
        inputSources(d.inputs?.[k]).some((s) => s.endsWith(".answer"))
      );
      add(
        "send",
        (answers.length ? answers : inputs)
          .map(([k, v]) => packetText(k, v))
          .join(" · ") || x.label + "()"
      );
      add("machine", x.label + " · " + (x.reason || x.status));
    } else if (x.kind === "read") {
      // Prefer fields referenced by the following survey templates.
      const refs = [];
      for (let j = i + 1; j <= pos; j++) {
        if (events[j].person !== x.person) continue;
        const after = events[j],
          spec = info.flow[after.idx].detail;
        if (after.kind === "read" && spec.target === d.target) break;
        for (const ref of [
          ...references(spec.question_options),
          ...references(spec.question_text),
        ]) {
          const [target, key] = ref.split(".");
          if (target === d.target && own(x.view || {}, key)) refs.push(key);
        }
      }
      const keys = refs.length ? [...new Set(refs)] : Object.keys(x.view || {});
      add(
        "receive",
        keys.map((k) => packetText(k, x.view[k])).join(" · ") || "Empty view"
      );
    } else if (x.kind === "compute")
      add("survey", packetText(x.label, x.answer));
  }
  return stages;
}
function connector(animate = false) {
  clearTimeout(sequenceTimer);
  const root = $("connector");
  root.hidden = info.mode !== "survey";
  if (root.hidden) return;
  const stages = exchangeStages();
  const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const latest = (kind) => stages.findLast((s) => s.kind === kind);
  const endpoint = stages.findLast((s) => s.target);
  root.classList.toggle("scripted", !!timer);
  const target =
    endpoint?.target ||
    info.machines[current().machine]?.name ||
    "State machine";
  const display = (id, text) => {
    const el = $(id);
    el.textContent = text;
    el.title = text;
  };
  display("surveyName", "Survey · " + respondent(current().person));
  display("machineName", target);
  function reset() {
    root.dataset.stage = "";
    display("surveyValue", human(current().label));
    display("machineValue", "State v" + (current().version ?? 0));
    for (const kind of ["send", "receive"]) display(kind + "Value", "");
  }
  function show(s) {
    root.dataset.stage = s.kind;
    if (s.target && $("machineName").textContent !== s.target) {
      display("machineName", s.target);
      display("sendValue", "");
      display("receiveValue", "");
    }
    display(s.kind + "Value", s.text);
    if (s.kind === "machine")
      display("machineValue", s.text + " · v" + s.version);
    if (s.kind === "send") {
      display("surveyValue", s.text);
      display(
        "machineValue",
        path().events[s.i].label + "() · v" + (s.version - 1)
      );
    }
    if (s.kind === "receive") display("surveyValue", "Receiving view");
    if (s.kind === "receive" && latest("machine")?.target !== s.target)
      display("machineValue", "View at v" + s.version);
  }
  function finish() {
    reset();
    for (const s of stages) show(s);
    root.dataset.stage = "";
    if (!latest("survey")) display("surveyValue", human(current().label));
    display("machineName", target);
    $("repeat").textContent = "↻ Replay";
  }
  function eventsAtStart(stage) {
    return Math.max(0, (stage.version ?? 0) - (stage.kind === "send" ? 1 : 0));
  }
  function run(steps) {
    clearTimeout(sequenceTimer);
    finish();
    if (!steps.length || reduced) return;
    if (steps.length === stages.length) {
      reset();
      const initial = eventsAtStart(steps[0]);
      display("machineValue", "State v" + initial);
      display(
        "surveyValue",
        steps[0].kind === "send" ? "Sending answer" : "Reading state"
      );
    }
    $("repeat").textContent = "Skip →";
    const next = () => {
      const s = steps.shift();
      if (!s) {
        finish();
        return;
      }
      show(s);
      sequenceTimer = setTimeout(next, timer ? 390 : 850);
    };
    next();
  }
  $("repeat").disabled = !stages.length || reduced || !!timer;
  $("repeat").onclick = () => {
    if (root.dataset.stage) {
      clearTimeout(sequenceTimer);
      finish();
    } else run([...stages]);
  };
  if (timer) run(stages.filter((s) => s.i === pos));
  else if (animate) run([...stages]);
  else finish();
}

// One node per interview, using the same history cursor as the card view.
// Each walkthrough uses the options rendered at the original read.
function raceControls(events) {
  const { question, command } = info.race;
  const people = info.people;
  const choices = people.map(
    (_, i) => events.find((x) => x.person === i && x.label === question).options
  );
  const prompt = {
    hold: "chooses",
    screen: "group",
    buy: "units",
    vote: "votes for",
  }[command];
  $("race").innerHTML =
    people
      .map(
        (p, i) =>
          "<label>" +
          esc(p.traits.respondent_id) +
          " " +
          prompt +
          ' <select id="slot' +
          i +
          '">' +
          options(choices[i], choices[i].indexOf(p.answers[question])) +
          "</select></label>"
      )
      .join("") +
    "<label>" +
    {
      hold: "First hold",
      screen: "First screened",
      buy: "First order",
      vote: "First vote",
    }[command] +
    ' <select id="leader">' +
    options(
      people.map((p) => p.traits.respondent_id),
      0
    ) +
    "</select></label>";
  $("race").onchange = () => {
    const pair = structuredClone(people);
    pair.forEach((p, i) => {
      p.answers[question] = choices[i][$("slot" + i).selectedIndex];
      p.traits.turn = i === $("leader").selectedIndex ? 0 : 1;
    });
    simulate(pair, [], { clear: true });
  };
}
function raceNote(command, writes, both, same, history) {
  const [first, second] = writes;
  const a = first && respondent(first.person),
    b = second && respondent(second.person);
  if (command === "screen") {
    const denied = writes.find((x) => x.reason === "type_quota_full");
    if (denied)
      return (
        a +
        " filled the only place in group " +
        first.inputs.group +
        ". " +
        respondent(denied.person) +
        " is screened out even though the other group is open."
      );
    const other = writes.find((x) => x.reason === "ineligible_type");
    if (other)
      return (
        respondent(other.person) +
        " selected Other. Only groups A and B have places in this survey."
      );
    if (second)
      return "Both were admitted. Each group has its own limit, so the two respondents can continue.";
    if (first)
      return (
        a +
        " took the only place in group " +
        first.inputs.group +
        ". The next application is checked against the updated count."
      );
    return "There is one place each in groups A and B. Both respondents check availability before either application is processed.";
  }
  if (command === "vote") {
    if (second)
      return same
        ? "Both votes count for the same activity. Two different voter IDs produced a tally of two."
        : "Both votes count. Each voter updates a separate entry, so reversing the order leaves the same tally.";
    if (first)
      return (
        a +
        " voted for " +
        first.inputs.activity +
        ". The other voter still sees an empty poll."
      );
    return "Both voters see an empty poll. Each submits a vote before seeing the other person’s choice.";
  }
  if (command === "buy") {
    const quote = history.find((x) => x.kind === "read")?.view.quoted_price;
    if (!first)
      return quote == null
        ? "The market issues a separate price quote to each buyer."
        : (both ? "Both buyers were quoted " : "The first quote is ") +
            quote +
            " per unit. Each unit sold raises the next price by 5. Choose zero to pass.";
    if (second?.reason === "stale_quote")
      return (
        a +
        " bought " +
        first.inputs.quantity +
        " at " +
        quote +
        " each. " +
        b +
        "’s old quote is rejected, leaving " +
        second.state.stock +
        " units in stock."
      );
    if (second)
      return writes.every((x) => x.inputs.quantity === 0)
        ? "Both passed. Stock and price are unchanged."
        : a +
            (first.inputs.quantity === 0
              ? " passed, so " + b + " could still buy at the original price."
              : " bought at the original price. " +
                b +
                " passed without buying.");
    return first.inputs.quantity === 0
      ? a + " passed. The other buyer’s quote remains valid."
      : a +
          " bought " +
          first.inputs.quantity +
          " at " +
          quote +
          " each. The other buyer’s original quote has expired.";
  }
  if (second?.reason === "slot_unavailable")
    return (
      b +
      " requested " +
      second.inputs.slot +
      " using the old list. The machine rejected the hold because " +
      a +
      " already held it."
    );
  if (second)
    return "Both holds succeeded. The second request used an older list, but its slot was still free.";
  if (first)
    return (
      a +
      " holds " +
      first.inputs.slot +
      ". " +
      respondent(1 - first.person) +
      " still sees the original list."
    );
  return both
    ? "Both saw the same availability at v0. " +
        (same ? "They chose the same slot." : "They chose different slots.")
    : "Each respondent reads the available slots before either submits a hold.";
}
function raceNodes(e) {
  const { command, question } = info.race;
  const history = path().events.slice(0, pos + 1);
  const writes = history.filter(
    (x) => x.kind === "write" && x.label === command
  );
  const choices = history.filter(
    (x) => x.kind === "question" && x.label === question
  );
  const both = choices.length === 2;
  for (let i = 0; i < 2; i++) {
    const mine = history.filter((x) => x.person === i);
    const first = mine.find((x) => x.kind === "read"),
      read = mine.findLast((x) => x.kind === "read");
    const choice = choices.find((x) => x.person === i),
      write = writes.find((x) => x.person === i);
    const confirmed = mine.some(
      (x) => x.label === "decide" && x.status === "applied"
    );
    const rejected = write?.status === "rejected";
    const stale =
      choice &&
      !write &&
      writes.some(
        (x) =>
          x.status === "applied" && (command !== "buy" || x.inputs.quantity > 0)
      );
    let status = first ? "Choosing" : "Waiting";
    if (choice) status = command === "hold" ? "Ready to hold" : "Ready";
    if (stale) status = command === "buy" ? "Expired quote" : "Stale view";
    if (write)
      status = {
        hold: "Held",
        screen: "Admitted",
        vote: "Vote counted",
        buy: write.inputs.quantity === 0 ? "Passed" : "Filled",
      }[command];
    if (rejected)
      status =
        {
          hold: "Hold rejected",
          screen: "Screened out",
          buy: "Order rejected",
        }[command] || "Rejected";
    if (confirmed) status = "Confirmed";
    let seen = "",
      receipt = "";
    if (first) {
      const v = first.view;
      if (command === "hold")
        seen = v.options
          .map(
            (t) =>
              '<span class="' +
              (t === choice?.answer ? "chosen" : "") +
              '">' +
              esc(t) +
              "</span>"
          )
          .join("");
      if (command === "screen")
        seen = "A · " + v.counts.A + "/1 &nbsp; B · " + v.counts.B + "/1";
      if (command === "buy")
        seen = esc(v.quoted_price) + " per unit · " + esc(v.stock) + " left";
      if (command === "vote") seen = Object.keys(v.votes).length + " votes";
    }
    if (read && read !== first) {
      const v = read.view;
      receipt = {
        hold: v.status,
        screen: v.admitted ? "Admitted" : "Screened out",
        buy: "Price " + v.price,
        vote: v.counts?.[choice?.answer] + " for this choice",
      }[command];
    }
    const node = $(i ? "rightNodes" : "leftNodes");
    node.innerHTML =
      '<button class="node raceNode tone' +
      i +
      (e.person === i ? " selected" : "") +
      (stale || rejected ? " conflict" : "") +
      '" data-index="' +
      i +
      '"><span class="avatar">' +
      esc(respondent(i)[0]) +
      "</span><b>" +
      esc(respondent(i)) +
      "</b><small>" +
      esc(status) +
      "</small>" +
      (first
        ? '<div class="seen">Saw at v' +
          first.version +
          "<div>" +
          seen +
          "</div></div>"
        : "") +
      (choice
        ? '<span class="answerLine">Chose ' + esc(choice.answer) + "</span>"
        : "") +
      (receipt
        ? '<span class="answerLine">Read v' +
          read.version +
          " · " +
          esc(receipt) +
          "</span>"
        : "") +
      "</button>";
  }
  $("overviewCount").textContent =
    "Two interviews · " +
    {
      hold: "One calendar",
      buy: "One market",
      screen: "Two group limits",
      vote: "One poll",
    }[command];
  $("lesson").textContent = raceNote(
    command,
    writes,
    both,
    both && choices[0].answer === choices[1].answer,
    history
  );
}
function drawOverview(e) {
  const { events, people } = path();
  const roster = $("card").querySelectorAll(".personTitle");
  if (info.parallel) raceNodes(e);
  else {
    const answers = new Map();
    for (let j = 0; j <= pos; j++) {
      const x = events[j];
      if (x.kind === "question" && own(x, "answer")) {
        if (!answers.has(x.person)) answers.set(x.person, []);
        answers.get(x.person).push(packetText(x.label, x.answer));
      }
    }

    const ready = $("card").querySelector(".ready button");
    const focus =
      expanded || timer ? e.person : Number(ready?.dataset.person ?? e.person);
    const size = 8,
      first = Math.floor(focus / size) * size,
      end = Math.min(first + size, people.length);
    const sides = [[], []];
    for (let i = first; i < end; i++) {
      const source = roster[i];
      const active = i === e.person;
      const name = respondent(i);
      const summary = answers.get(i)?.join(" · ");
      const role = people[i].traits?.role;
      const status = source.parentElement.classList.contains("done")
        ? "✓ Complete"
        : source.disabled
        ? source.querySelector(".action").textContent
        : active && expanded
        ? "In progress"
        : "Start →";
      const subtitle = summary || role || "No answers yet";
      const avatar = name.startsWith("Respondent ")
        ? String(i + 1)
        : name.slice(0, 2).toUpperCase();
      sides[(i - first) % 2].push(
        '<button class="node tone' +
          (i % 4) +
          (active ? " selected" : "") +
          '" data-index="' +
          i +
          '" ' +
          (source.disabled ? "disabled" : "") +
          ' title="' +
          esc(name + " · " + subtitle) +
          '"><span class="avatar">' +
          esc(avatar) +
          "</span><b>" +
          esc(name) +
          "</b><small>" +
          esc(status) +
          '</small><span class="answerLine">' +
          esc(subtitle) +
          "</span></button>"
      );
    }
    $("leftNodes").innerHTML = sides[0].join("");
    $("rightNodes").innerHTML = sides[1].join("");
    $("overviewCount").textContent =
      $("card").querySelector('[role="status"]').textContent +
      (people.length > size ? " · Showing " + (first + 1) + "–" + end : "");
  }
  const m = info.machines[e.machine];
  $("hubName").textContent = m?.name || "Shared state";
  $("hubScope").textContent =
    e.scope === undefined
      ? "Awaiting state"
      : "Scope " + JSON.stringify(e.scope) + " · v" + e.version;
  const hub = $("hubChart");
  const html = $("visual").querySelector(".label")
    ? Array.from($("visual").children)
        .slice(1)
        .map((x) => x.outerHTML)
        .join("")
    : "";
  if (hub.innerHTML !== html) {
    const prior = Array.from(
      hub.querySelectorAll(".track i"),
      (x) => x.style.width
    );
    hub.innerHTML = html;
    if (!matchMedia("(prefers-reduced-motion: reduce)").matches) {
      hub.querySelectorAll(".track i").forEach((x, i) => {
        if (prior[i])
          x.animate([{ width: prior[i] }, { width: x.style.width }], {
            duration: Math.min(360, intervalMs()),
          });
      });
    }
  }
  const direction =
    e.kind === "read" ? "read" : e.kind === "write" ? "write" : "";
  $("network").dataset.direction = direction;
  const packet = exchangeStages().find((s) => s.i === pos);
  const text =
    packet?.text ||
    (own(e, "answer") ? packetText(e.label, e.answer) : e.text || e.label);
  $("actionName").textContent =
    direction === "read"
      ? "Machine → " + respondent(e.person)
      : direction === "write"
      ? respondent(e.person) + " → Machine"
      : respondent(e.person) + " · " + human(e.kind);
  $("actionValue").textContent = e.reason
    ? text + " · " + human(e.reason)
    : text;
  $("actionValue").title = text;
  $("hubEvent").textContent =
    e.kind === "write"
      ? human(e.label) + " · " + e.status
      : e.kind === "read"
      ? "View returned"
      : human(e.label);
  $("network").onclick = (ev) => {
    const button = ev.target.closest(".node");
    if (!button) return;
    const i = Number(button.dataset.index);
    if (info.parallel) {
      const last = events.findLastIndex((x, j) => j <= pos && x.person === i);
      if (last >= 0) {
        tab = "visibility";
        walk(last);
      }
      return;
    }
    setOverview(false);
    if (!roster[i].closest(".expanded")) roster[i].click();
    else {
      pause();
      draw();
    }
  };
  drawLinks();
}
function drawLinks() {
  const area = $("network");
  if (!overview || !path() || !area.offsetWidth) return;
  const bounds = area.getBoundingClientRect();
  // End each wire on the edge of the card so the packet stays visible.
  const hub = $("hub").getBoundingClientRect();
  const vertical = matchMedia("(max-width: 700px)").matches;
  const direction = area.dataset.direction;
  let transfer;
  $("links").innerHTML = Array.from(area.querySelectorAll(".node"), (node) => {
    const rect = node.getBoundingClientRect();
    const x = rect.left + rect.width / 2 - bounds.left;
    const y = rect.top + rect.height / 2 - bounds.top;
    const left = rect.left < hub.left,
      above = rect.top < hub.top;
    const from = vertical
      ? [x, (above ? rect.bottom : rect.top) - bounds.top]
      : [(left ? rect.right : rect.left) - bounds.left, y];
    const to = vertical
      ? [
          hub.left + hub.width / 2 - bounds.left,
          (above ? hub.top : hub.bottom) - bounds.top,
        ]
      : [
          (left ? hub.left : hub.right) - bounds.left,
          hub.top + hub.height / 2 - bounds.top,
        ];
    const active = node.classList.contains("selected");
    if (active && direction)
      transfer = direction === "write" ? [from, to] : [to, from];
    return (
      '<path d="M ' +
      from.join(" ") +
      " L " +
      to.join(" ") +
      '" class="' +
      (active ? "connected" : "") +
      '"/>'
    );
  }).join("");
  if (!transfer) return;
  const dot = document.createElementNS("http://www.w3.org/2000/svg", "circle");
  dot.setAttribute("r", "6");
  dot.setAttribute("fill", "currentColor");
  dot.setAttribute("stroke", "white");
  $("links").append(dot);
  const frames = transfer.map(([x, y]) => ({
    transform: "translate(" + x + "px," + y + "px)",
  }));
  dot.style.transform = frames[1].transform;
  if (!matchMedia("(prefers-reduced-motion: reduce)").matches) {
    dot.animate(frames, {
      duration: Math.min(720, intervalMs() * 0.93),
      easing: "ease-in-out",
    });
  }
}
function setOverview(value) {
  overview = Boolean(info.parallel || (value && info.mode === "survey"));
  $("networkPanel").hidden = !overview;
  $("grid").classList.toggle("overview", overview);
  $("layout").textContent = overview ? "Respondent cards" : "Bird’s-eye view";
  $("layout").setAttribute("aria-pressed", String(overview));
  if (info.examples)
    history.replaceState(
      null,
      "",
      "#" + info.example + (overview ? "/overview" : "")
    );
}
function intervalMs() {
  return $("speed").value === "fit"
    ? Math.max(20, Math.min(1500, 20000 / path().events.length))
    : 850 / Number($("speed").value);
}

function draw(animate = false) {
  const e = current(),
    p = path().people?.[e.person];
  $("subtitle").textContent = p
    ? !expanded
      ? path().playingBack || canRunScript()
        ? "Open the next respondent to continue."
        : "Finished. Open a completed response to review it."
      : "Respondent " +
        (e.person + 1) +
        " of " +
        path().people.length +
        "   ·   Round " +
        (p.round || 1) +
        "   ·   " +
        respondent(e.person)
    : info.mode === "machine"
    ? "Isolated command sandbox"
    : "Saved state events · " + (e.execution || "");
  if (info.auctionCases)
    $("subtitle").textContent = e.complete
      ? "Trading complete"
      : respondent(e.person) +
        " · " +
        e.state.trades.length +
        (e.state.trades.length === 1 ? " trade" : " trades");
  if (info.scripts)
    $("subtitle").textContent = e.complete
      ? "Both rounds settled"
      : respondent(e.person) + " · Round " + p.round;
  if (info.timed) {
    const simulated = path().people.some((p) => p.simulated);
    $("subtitle").textContent +=
      " · " +
      (simulated
        ? "Includes scripted times"
        : info.scripted
        ? "Timing open questions · Script uses sample times"
        : "Timing open questions");
  }
  if (recording)
    $("subtitle").textContent =
      "Recorded events · Drag the slider to inspect a step.";
  if (overview)
    $("subtitle").textContent = "Select a respondent to open their card.";
  if (info.parallel)
    $("subtitle").textContent =
      "Change a choice or reverse the order, then press Play.";
  $("back").disabled = !pos;
  $("step").disabled = pos === path().events.length - 1;
  $("play").textContent = timer
    ? "Ⅱ Pause"
    : info.scripted && canRunScript()
    ? "▶ Run script"
    : "▶ Play";
  $("play").disabled = busy || (!info.scripted && path().events.length < 2);
  flow(e);
  if (!info.parallel) card(e);
  inspect(e);
  timeline();
  if (overview) {
    clearTimeout(sequenceTimer);
    drawOverview(e);
  } else connector(animate);
  startTiming();
}
function canRunScript() {
  if (info.auctionCases) return path().events.length === 2;
  const last = path().events.at(-1);
  return path().pending || (last.kind === "question" && !own(last, "answer"));
}
$("noPoints").onclick = () => {
  const people = structuredClone(info.people);
  for (const e of path().events) {
    if (e.kind !== "question") continue;
    people[e.person].answers =
      e.label === "points"
        ? { points: Object.fromEntries(e.options.map((k) => [k, 0])) }
        : { contribution: e.answer };
  }
  simulate(people, [], { auto: true, fork: true, start: 0 });
};
$("pondCompare").onclick = () => $("compare").click();
function harvestPlan(people) {
  const script = info.scripts[$("harvestPlan").selectedIndex];
  return people.map((p) => ({ ...p, script }));
}
$("pondRun").onclick = () =>
  simulate(harvestPlan(info.people), [], {
    auto: true,
    fork: path().events.length > 2,
    start: 0,
  });
$("compareCascade").onclick = () => $("compare").click();
$("signals").onclick = () =>
  simulate(
    info.people.map((p) => ({ ...p, follow_signal: true })),
    [],
    { auto: true, fork: true, start: 0 }
  );
$("marketCompare").onclick = () => $("compare").click();
$("marketRun").onclick = () =>
  simulate(
    info.people,
    [{ script: info.auctionCases[$("marketCase").selectedIndex] }],
    { auto: true, fork: path().events.length > 2, start: 0 }
  );
$("play").onclick = () => {
  if (info.auctionCases && !recording && !timer && canRunScript())
    return $("marketRun").click();
  if (timer) return play();
  if (info.scripted && canRunScript())
    return simulate(
      info.scripts ? harvestPlan(path().people) : path().people,
      [],
      {
        auto: true,
        start: pos,
      }
    );
  play();
};
$("layout").onclick = () => {
  pause();
  setOverview(!overview);
  draw();
};
$("speed").onchange = () => {
  if (timer) {
    pause();
    play();
  }
};
new ResizeObserver(drawLinks).observe($("network"));
$("seek").oninput = () => walk(Number($("seek").value));
$("begin").onclick = () => walk(0);
$("end").onclick = () => walk(path().events.length - 1);
$("step").onclick = () => walk(pos + 1);
$("back").onclick = () => walk(pos - 1);
$("reset").onclick = reset;
$("definition").onclick = () =>
  modal(
    "Machine definition",
    Object.values(info.machines)
      .map(
        (m) =>
          "<h3>" +
          esc(m.name) +
          "</h3>" +
          details("Constants", pre(m.constants)) +
          details("Participant view", pre(m.view)) +
          Object.entries(m.commands)
            .map(([name, c]) => details(name, pre(c)))
            .join("") +
          details(
            "Completion and close",
            pre({ when: m.complete_when, effects: m.close })
          ) +
          details("Serialized definition", pre(m.definition))
      )
      .join("")
  );
$("setup").onclick = () => {
  const people = path()?.people || info.people;
  modal(
    "Participants and scenarios",
    hint(
      "One interview per row, in execution order. Edit traits, scenario, round and answers. Omit an answer to stop and enter it yourself."
    ) +
      '<textarea id="people" aria-label="Participants JSON">' +
      pretty(people) +
      '</textarea><div class="row"><button id="add">Add participant</button><button class="primary" id="apply">Run this path</button></div><p id="invalid"></p>'
  );
  const parse = () => {
    const v = JSON.parse($("people").value);
    if (!Array.isArray(v) || !v.length) throw Error("Enter a nonempty array.");
    return v;
  };
  $("add").onclick = () => {
    try {
      const v = parse();
      v.push({
        traits: { ...v.at(-1).traits },
        scenario: { ...v.at(-1).scenario },
        answers: {},
      });
      $("people").value = JSON.stringify(v, null, 2);
    } catch (err) {
      $("invalid").textContent = err.message;
    }
  };
  $("apply").onclick = () => {
    try {
      const v = parse();
      $("modal").close();
      simulate(v, [], { fork: true });
    } catch (err) {
      $("invalid").textContent = err.message;
    }
  };
};
$("branch").onchange = () => {
  active = $("branch").selectedIndex;
  walk(pos);
};
$("compare").onclick = () => {
  const settled = info.auctionCases && current().complete;
  const lastSettlement = paths.findLastIndex(
    (p, i) => i !== active && p.events.at(-1).complete
  );
  modal(
    "Compare paths",
    hint(
      settled
        ? "Compare trade prices and final payoffs across completed sessions."
        : info.auctionCases
        ? "Compare the same event number in both trading sessions."
        : "Compare the current step with the same participant and step in another path."
    ) +
      '<select id="other" aria-label="Compare with">' +
      options(
        paths.map((_, i) => (i ? "Path " + (i + 1) : "Original")),
        settled && lastSettlement >= 0
          ? lastSettlement
          : active
          ? active - 1
          : 1
      ) +
      '</select><div id="comparison"></div>'
  );
  function compare() {
    const e = current(),
      alt = paths[$("other").selectedIndex],
      other = settled
        ? alt.events.at(-1)
        : info.mode === "machine" || info.auctionCases
        ? alt.events[pos]
        : alt.events.find((x) => x.idx === e.idx && x.person === e.person);
    if (
      info.template === "information-cascade" &&
      e.complete &&
      other?.complete
    ) {
      $("comparison").innerHTML = compareCascade(other.state, e.state);
      return;
    }
    if (settled) {
      if (!other?.complete) {
        $("comparison").innerHTML = hint("The selected path is still trading.");
        return;
      }
      const tape = (x) =>
        x.state.trades.map((t) => t.price).join(" · ") || "No trades";
      $("comparison").innerHTML =
        '<table class="urnTable"><thead><tr><th>Outcome</th><th>Selected path</th><th>Current path</th></tr></thead><tbody><tr><th>Trade prices</th><td>' +
        esc(tape(other)) +
        "</td><td>" +
        esc(tape(e)) +
        "</td></tr>" +
        Object.keys(e.payoffs)
          .map(
            (k) =>
              "<tr><th>" +
              esc(k) +
              " payoff</th><td>" +
              esc(other.payoffs[k]) +
              "</td><td>" +
              esc(e.payoffs[k]) +
              "</td></tr>"
          )
          .join("") +
        "</tbody></table>";
      return;
    }
    if (isGoods() && e.complete && other?.complete) {
      const a = other.state.cumulative,
        b = e.state.cumulative;
      $("comparison").innerHTML =
        '<table class="urnTable"><thead><tr><th>Tokens</th><th>Selected path</th><th>Current path</th><th>Change</th></tr></thead><tbody>' +
        [...Object.keys(b), "Group"]
          .map((k) => {
            const x = k === "Group" ? sumMap(a) : a[k],
              y = k === "Group" ? sumMap(b) : b[k];
            return (
              "<tr><th>" +
              esc(k) +
              "</th><td>" +
              qty(x) +
              "</td><td>" +
              qty(y) +
              "</td><td>" +
              (y > x ? "+" : "") +
              qty(y - x) +
              "</td></tr>"
            );
          })
          .join("") +
        "</tbody></table>";
      return;
    }
    if (isPond() && e.complete && other?.complete) {
      $("comparison").innerHTML = pondCompare(other.state, e.state);
      return;
    }
    $("comparison").innerHTML = other
      ? hint("Selected path → current path") +
        diff(
          { answer: other.answer, state: other.state, view: other.view },
          { answer: e.answer, state: e.state, view: e.view }
        )
      : hint("The other path did not reach this step.");
  }
  $("other").onchange = compare;
  compare();
};
$("examples").onchange = () => load(info.examples[$("examples").selectedIndex]);
for (const id of ["visibility", "exchange", "view", "diff", "state"])
  $(id).onclick = () => {
    tab = id;
    inspect(current());
  };
document.addEventListener("keydown", (e) => {
  if (
    !path() ||
    $("modal").open ||
    e.target.matches("select,input,textarea") ||
    busy
  )
    return;
  if (e.key === "ArrowRight") walk(pos + 1);
  if (e.key === "ArrowLeft") walk(pos - 1);
});
window.addEventListener("hashchange", () => {
  const [example, layout] = location.hash.slice(1).split("/");
  if (busy || !info?.examples?.includes(example)) return;
  overview = layout === "overview";
  if (example !== info.example) load(example);
  else {
    setOverview(overview);
    draw();
  }
});
load(location.hash.slice(1).split("/")[0] || undefined);
