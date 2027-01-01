"use strict";
const $ = (id) => document.getElementById(id);
const meta = JSON.parse($("meta").textContent);
const main = document.querySelector("main");
const aside = document.querySelector("aside");
const num = (n) => n.toLocaleString("en-US");
const quoted = (name) => '"' + name.replaceAll('"', '""') + '"';
const friendly = (text) => text.replaceAll("_", " ").replace(/^./, (c) => c.toUpperCase());
const display = (value) =>
  value === null ? "NULL" : value instanceof Uint8Array ? "[" + value.length + " bytes]" : String(value);
const el = (tag, text) => {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  return node;
};
function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  const use = document.createElementNS(svg.namespaceURI, "use");
  use.setAttribute("href", "#" + name);
  svg.setAttribute("aria-hidden", "true");
  svg.append(use);
  return svg;
}
function decode(id) {
  const text = $(id).textContent;
  if (Uint8Array.fromBase64) return Uint8Array.fromBase64(text);
  const data = atob(text);
  const bytes = new Uint8Array(data.length);
  for (let i = 0; i < data.length; i++) bytes[i] = data.charCodeAt(i);
  return bytes;
}
function download(name, type, content) {
  const link = el("a");
  link.href = URL.createObjectURL(new Blob([content], { type }));
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 30000);
}
$("save").onclick = () => download(meta.title + ".sqlite", "application/vnd.sqlite3", decode("bytes"));
$("toggle").onclick = () => aside.classList.toggle("open");
main.addEventListener("click", () => aside.classList.remove("open"));
$("title").textContent = meta.title;
document.title = meta.title + " · Results explorer";
function stats(counts) {
  $("stats").replaceChildren();
  for (const [symbol, table] of [
    ["person", "interviews"],
    ["ask", "questions"],
    ["chat", "responses"],
  ]) {
    const n = counts ? counts[table] : meta.tables[table].row_count;
    const item = el("span");
    item.append(icon(symbol), el("b", num(n)), n === 1 ? table.slice(0, -1) : table);
    $("stats").append(item);
  }
}
stats();

// Only expose interactive controls once SQLite can accept queries.
const layout = document.querySelector(".layout");
let worker, runLocal, workerURL;
let serial = 0,
  pending,
  timer;

function idle() {
  clearTimeout(timer);
  $("progress").hidden = true;
  $("run").disabled = false;
}
function failure(message) {
  idle();
  $("error").hidden = false;
  $("error").textContent = message;
}
function receive({ id, error, results }) {
  if (id !== serial) return;
  idle();
  if (error) return failure(error);
  pending(...results);
}
function request(queries, callback) {
  const id = ++serial;
  pending = callback;
  clearTimeout(timer);
  $("run").disabled = true;
  $("error").hidden = $("results").hidden = true;
  if (worker) {
    timer = setTimeout(() => ($("progress").hidden = false), 350);
    worker.postMessage({ id, queries });
  } else if (runLocal) {
    try {
      receive({ id, results: runLocal(queries) });
    } catch (error) {
      failure(error.message);
    }
  }
}

function withTimeout(promise, ms) {
  let timeout;
  const expired = new Promise((_, reject) => {
    timeout = setTimeout(() => reject(Error("SQLite startup timed out.")), ms);
  });
  return Promise.race([promise, expired]).finally(() => clearTimeout(timeout));
}

function launchWorker() {
  // Keep the URL alive for restarts. WebKit resolves it asynchronously.
  if (!workerURL)
    workerURL = URL.createObjectURL(new Blob([$("worker").textContent], { type: "text/javascript" }));
  worker = new Worker(workerURL);
  return new Promise((resolve, reject) => {
    worker.onerror = (event) => {
      event.preventDefault();
      reject(Error(event.message || "Worker unavailable"));
    };
    worker.onmessageerror = () => reject(Error("Worker unavailable"));
    worker.onmessage = ({ data }) => (data.ready ? resolve() : reject(Error(data.error)));
    const bytes = decode("bytes"),
      wasm = decode("wasm");
    worker.postMessage({ bytes, wasm }, [bytes.buffer, wasm.buffer]);
  });
}

async function boot(resume) {
  worker?.terminate();
  worker = runLocal = null;
  ++serial;
  idle();
  $("status").textContent = "Opening database…";
  $("run").disabled = true;
  $("save").hidden = false;
  layout.inert = true;
  try {
    await withTimeout(launchWorker(), 6000);
    worker.onmessage = ({ data }) => receive(data);
    worker.onerror = worker.onmessageerror = () => {
      failure("The query worker stopped. Reload the file to restart SQLite.");
    };
  } catch {
    worker?.terminate();
    worker = null;
    $("status").textContent = "Opening locally…";
    try {
      runLocal = await withTimeout(openResultsDatabase(decode("bytes"), decode("wasm")), 12000);
    } catch (error) {
      $("status").textContent = "Preview";
      $("help").textContent =
        "SQLite could not start. Open the saved HTML file in a browser with JavaScript and WebAssembly enabled. " +
        error.message;
      $("preview").hidden = false;
      layout.hidden = true;
      document.body.classList.remove("ready");
      return;
    }
  }
  $("compat").hidden = !runLocal;
  $("status").textContent = "Offline";
  $("preview").hidden = true;
  layout.hidden = layout.inert = false;
  document.body.classList.add("ready");
  idle();
  resume();
}
$("cancel").onclick = () => boot(() => failure("Query cancelled. The original database is ready."));

// The question overview reads the same SQLite file as the SQL editor.
let questions = [],
  current,
  breakdown,
  selected,
  rawSQL,
  chartSQL;
const interviews = new Map();
function start() {
  request(
    [
      { sql: "SELECT result_set_id, interview_count FROM result_sets ORDER BY rowid", limit: Infinity },
      {
        sql: `SELECT q.question_id, q.result_set_id, q.question_name, q.question_type,
                 q.question_text, COUNT(r.answer_json), COUNT(r.interview_id)
          FROM questions q LEFT JOIN responses r USING (question_id)
          GROUP BY q.question_id ORDER BY q.question_id`,
        limit: Infinity,
      },
    ],
    (sets, inventory) => {
      if (sets.truncated || inventory.truncated) {
        return failure(
          "The question inventory exceeds the preview size. Use the SQL editor to select a smaller group.",
        );
      }
      questions = inventory.rows.map(([id, set, name, type, text, n, rows]) => ({
        id: Number(id),
        set,
        name,
        type,
        text,
        n: Number(n),
        rows: Number(rows),
      }));
      for (const [set, count] of sets.rows) {
        interviews.set(set, Number(count));
        $("sets").add(new Option(set, set));
      }
      if (!questions.length) return browse("interviews", meta.tables.interviews);
      $("sets").value = questions[0].set;
      chooseSet();
    },
  );
}
function chooseSet() {
  const list = questions.filter((q) => q.set === $("sets").value);
  $("questions").replaceChildren();
  for (const q of list) $("questions").add(new Option("Q" + q.id + "   /   " + q.name, q.id));
  const first = list.find(
    (q) => q.n && ["multiple_choice", "checkbox", "rank", "yes_no", "linear_scale"].includes(q.type),
  );
  if (first) $("questions").value = first.id;
  overview();
}
$("sets").onchange = chooseSet;
$("questions").onchange = overview;
$("prevQ").onclick = () => {
  $("questions").selectedIndex--;
  overview();
};
$("nextQ").onclick = () => {
  $("questions").selectedIndex++;
  overview();
};
$("home").onclick = overview;
function mode(home, table) {
  aside.classList.remove("open");
  main.scrollTop = 0;
  $("sets").hidden = !home || $("sets").length < 2;
  if (!home) stats();
  $("survey").hidden = !home;
  $("editor").hidden = home;
  $("clear").hidden = true;
  $("home").classList.toggle("active", home);
  $("sql").classList.toggle("active", !home && !table);
  for (const b of document.querySelectorAll("#relations button")) {
    b.classList.toggle("active", b.title === table);
  }
}
function overview() {
  if (!questions.length) return browse("interviews", meta.tables.interviews);
  mode(true);
  const menu = $("questions");
  const list = questions.filter((q) => q.set === $("sets").value);
  stats({
    interviews: interviews.get($("sets").value),
    questions: list.length,
    responses: list.reduce((sum, q) => sum + q.rows, 0),
  });
  current = questions.find((q) => q.id === Number(menu.value));
  $("prevQ").disabled = menu.selectedIndex <= 0;
  $("nextQ").disabled = menu.selectedIndex >= menu.length - 1;
  $("chart").replaceChildren();
  $("error").hidden = true;
  $("seeSQL").disabled = !current;
  selected = null;
  if (!current) {
    $("kind").textContent = $("description").textContent = "";
    $("question").textContent = "No questions in this result set";
    ++serial;
    idle();
    $("results").hidden = true;
    return;
  }
  const { id, type, text, name, n } = current;
  $("kind").textContent = friendly(type || "Answer");
  $("question").textContent = text || name;
  const fields = ["agent.name", "scenario.wave", "model.model", "iteration.iteration"]
    .filter((c) => meta.tables.interviews.columns.includes(c))
    .map(
      (c) =>
        ", i." + quoted(c) + " AS " + quoted(c.split(".")[0] === "agent" ? "agent" : c.split(".")[1]),
    );
  rawSQL = `SELECT r.interview_id${fields.join("")}, r.answer_json AS answer
FROM responses r JOIN interviews i ON i._id = r.interview_id
WHERE r.question_id = ${id}`;
  breakdown = null;
  let note = "";
  if (type === "rank" || ["checkbox", "checkbox_with_other", "top_k"].includes(type)) {
    const rank = type === "rank";
    breakdown = `SELECT interview_id, option AS answer FROM ${rank ? "rankings" : "selections"}
WHERE question_id = ${id}${rank ? " AND rank = 1" : ""}`;
    note = rank ? "First choices" : "Share selecting each option";
  } else if (type === "list") {
    breakdown = `SELECT r.interview_id, CAST(j.value AS TEXT) AS answer
FROM responses r, json_each(r.answer_json) j
WHERE r.question_id = ${id} AND j.type NOT IN ('array', 'object', 'null')`;
    note = "Share mentioning each item";
  } else if (
    [
      "multiple_choice",
      "linear_scale",
      "likert_five",
      "yes_no",
      "numerical",
      "dropdown",
      "boolean",
    ].includes(type)
  ) {
    breakdown = `SELECT interview_id, CASE json_type(answer_json)
  WHEN 'true' THEN 'true' WHEN 'false' THEN 'false'
  ELSE CAST(json_extract(answer_json, '$') AS TEXT) END AS answer
FROM responses WHERE question_id = ${id} AND answer_json IS NOT NULL`;
    note = "Answer distribution";
  }
  const base = num(n) + " answered" + (current.rows > n ? " · " + num(current.rows - n) + " null" : "");
  $("description").textContent = (note ? note + " · " : "") + base;
  chartSQL =
    breakdown &&
    `WITH choices AS (
  ${breakdown.replaceAll("\n", "\n  ")}
)
SELECT answer, COUNT(DISTINCT interview_id) AS interviews
FROM choices GROUP BY answer
ORDER BY interviews DESC, answer LIMIT 10`;
  const queries = [{ sql: rawSQL + "\nORDER BY r.interview_id" }];
  if (chartSQL) queries.push({ sql: chartSQL });
  request(queries, (rows, counts) => {
    if (counts?.rows.length) {
      if (counts.rows.length === 10) $("description").textContent += " · Top 10";
      $("description").textContent += " · Select a bar to filter";
      for (const [answer, count] of counts.rows) {
        const label = answer === "" ? "(blank)" : display(answer);
        const share = (Number(count) / n) * 100;
        const button = el("button");
        button.className = "bar";
        button.title = "Filter by " + label;
        button.setAttribute("aria-pressed", "false");
        const track = el("i"),
          fill = el("em");
        fill.style.width = share + "%";
        track.append(fill);
        button.append(
          el("span", label),
          track,
          el("b", num(count)),
          el("small", +share.toFixed(1) + "%"),
        );
        button.onclick = () => chooseAnswer(button, answer);
        $("chart").append(button);
      }
    } else if (chartSQL) {
      chartSQL = null;
      $("description").textContent = base;
    }
    result(rows, "Responses", true);
  });
}
function chooseAnswer(button, answer) {
  selected = selected === button ? null : button;
  for (const bar of $("chart").children) bar.setAttribute("aria-pressed", String(bar === selected));
  $("clear").hidden = !selected;
  $("clear").textContent = selected ? selected.firstChild.textContent + "  ×" : "";
  const condition = selected
    ? `
AND r.interview_id IN (SELECT interview_id FROM (${breakdown}) WHERE answer IS ?)`
    : "";
  request(
    [{ sql: rawSQL + condition + "\nORDER BY r.interview_id", params: selected ? [answer] : [] }],
    (rows) => result(rows, "Responses", true),
  );
}
$("clear").onclick = () => chooseAnswer(null);
$("seeSQL").onclick = () => openSQL(chartSQL || rawSQL);

// Database navigation and SQL editing.
function listRelations() {
  const search = $("find").value.toLowerCase();
  const container = $("relations");
  container.replaceChildren();
  for (const [title, items, symbol] of [
    ["Views", meta.views, "view"],
    ["Tables", meta.tables, "table"],
  ]) {
    const names = Object.keys(items).filter((name) => name.toLowerCase().includes(search));
    if (!names.length) continue;
    const section = el("details");
    section.open = true;
    section.append(el("summary", title + "  (" + names.length + ")"));
    names.sort((a, b) => !items[a].row_count - !items[b].row_count || a.localeCompare(b));
    for (const name of names) {
      const button = el("button");
      button.title = name;
      button.append(icon(symbol), el("span", name), el("small", num(items[name].row_count)));
      button.onclick = () => browse(name, items[name]);
      section.append(button);
    }
    container.append(section);
  }
  if (!container.children.length) container.append(el("p", "No matching tables or views."));
}
$("find").oninput = listRelations;
listRelations();
function browse(name, info) {
  openSQL("SELECT * FROM " + quoted(name), name);
  const panel = $("schema");
  panel.hidden = false;
  panel.querySelector("summary").textContent = name + " · " + info.columns.length + " columns and joins";
  const columns = panel.querySelector("div");
  columns.replaceChildren();
  for (const col of info.columns) {
    const key = info.foreign_keys?.find((f) => f.columns.includes(col));
    const ref = key
      ? key.references + "." + key.referenced_columns[key.columns.indexOf(col)]
      : info.joins?.[col];
    const button = el("button", col + "  " + (info.column_types[col] || "") + (ref ? " → " + ref : ""));
    button.title = "Insert quoted column";
    button.onclick = () => {
      const input = $("query");
      input.setRangeText(quoted(col), input.selectionStart, input.selectionEnd, "end");
      input.focus();
    };
    columns.append(button);
  }
}
const examples = $("examples");
examples.add(new Option("Example queries…", ""));
for (const [name, query] of Object.entries(meta.examples))
  examples.add(new Option(friendly(name), query));
for (const [name, info] of Object.entries(meta.tables)) {
  if (info.example_query) examples.add(new Option("Join " + name, info.example_query));
}
examples.onchange = () => {
  if (examples.value) openSQL(examples.value);
};
$("sql").onclick = () => openSQL($("query").value || meta.examples.question_inventory);
function openSQL(sql, table) {
  mode(false, table);
  $("schema").hidden = true;
  $("query").value = sql;
  $("query").rows = Math.min(12, Math.max(6, sql.split("\n").length));
  examples.selectedIndex = 0;
  run();
}
function run() {
  if ($("editor").hidden) return;
  request([{ sql: $("query").value }], (data) => result(data, "Query results", false));
}
$("run").onclick = run;
$("query").onkeydown = (event) => {
  if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
    event.preventDefault();
    run();
  }
};

// Preview, filter, sort and export the current result without changing SQLite.
let data, visible, page, sort, direction;
const pageSize = 25;
const collator = new Intl.Collator(undefined, { numeric: true });
function result(rows, label, answers) {
  data = rows;
  if (answers) {
    for (const row of data.rows) {
      const i = row.length - 1;
      if (typeof row[i] === "string" && row[i].startsWith('"')) row[i] = JSON.parse(row[i]);
    }
  }
  $("label").textContent = label;
  $("limit").hidden = !data.truncated;
  $("results").hidden = false;
  $("filter").value = "";
  sort = -1;
  update();
}
function update() {
  const term = $("filter").value.toLowerCase();
  visible = data.rows.filter((row) => !term || row.some((v) => display(v).toLowerCase().includes(term)));
  if (sort >= 0)
    visible.sort((a, b) => {
      const left = a[sort],
        right = b[sort];
      const numeric = (x) => typeof x === "number" || typeof x === "bigint";
      return (
        direction *
        (numeric(left) && numeric(right)
          ? left < right
            ? -1
            : left > right
              ? 1
              : 0
          : collator.compare(display(left), display(right)))
      );
    });
  page = 0;
  const head = el("tr");
  data.columns.forEach((col, i) => {
    const th = el("th");
    const button = el("button", col + (sort === i ? (direction === 1 ? " ↑" : " ↓") : ""));
    button.onclick = () => {
      direction = sort === i ? -direction : 1;
      sort = i;
      update();
    };
    th.append(button);
    head.append(th);
  });
  document.querySelector("thead").replaceChildren(head);
  drawPage();
}
function drawPage() {
  const start = page * pageSize;
  const body = document.querySelector("tbody");
  body.replaceChildren();
  for (const row of visible.slice(start, start + pageSize)) {
    const tr = el("tr");
    tr.tabIndex = 0;
    tr.onclick = () => inspect(row);
    tr.onkeydown = (e) => {
      if (e.key === "Enter") inspect(row);
    };
    for (const value of row) {
      const text = display(value);
      const cell = el("td", text.length > 250 ? text.slice(0, 250) + "…" : text);
      if (value === null) cell.className = "null";
      tr.append(cell);
    }
    body.append(tr);
  }
  if (!visible.length) {
    const tr = el("tr"),
      cell = el("td", data.rows.length ? "No matching rows" : "No rows returned");
    cell.colSpan = data.columns.length;
    tr.append(cell);
    body.append(tr);
  }
  $("range").textContent =
    (visible.length
      ? num(start + 1) + "–" + num(Math.min(start + pageSize, visible.length)) + " of "
      : "") +
    num(visible.length) +
    " rows";
  $("prev").disabled = page === 0;
  $("nextPage").disabled = start + pageSize >= visible.length;
  document.querySelector(".scroll").scrollTop = 0;
}
$("prev").onclick = () => {
  page--;
  drawPage();
};
$("nextPage").onclick = () => {
  page++;
  drawPage();
};
$("filter").oninput = update;
const dialog = document.querySelector("dialog");
function inspect(row) {
  const fields = dialog.querySelector("dl");
  fields.replaceChildren();
  data.columns.forEach((col, i) => {
    fields.append(el("dt", col), el("dd", display(row[i])));
  });
  dialog.showModal();
}
$("dismiss").onclick = () => dialog.close();
dialog.onclick = (event) => {
  if (event.target === dialog) dialog.close();
};
$("csv").onclick = () => {
  function cell(v) {
    let text = v === null ? "" : display(v);
    if (typeof v === "string" && /^\s*[=+@-]/.test(text)) text = "'" + text;
    return '"' + text.replaceAll('"', '""') + '"';
  }
  download(
    "results.csv",
    "text/csv;charset=utf-8",
    [data.columns, ...visible].map((row) => row.map(cell).join(",")).join("\r\n"),
  );
};
boot(start);
