"""Build an offline Expected Parrot page from grouped single-choice counts."""

import argparse
import csv
from html import escape
from pathlib import Path

from edsl.base.html_artifacts import EDSL_BRAND_HTML, render_standalone_html


def read_counts(source):
    rows = []
    with source.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if not {"segment", "answer", "n"}.issubset(reader.fieldnames or []):
            raise ValueError("Expected CSV columns segment, answer, n")
        for row in reader:
            if None in row or not row["answer"] or not row["segment"]:
                raise ValueError(f"Check the CSV fields on line {reader.line_num}")
            count = row["n"]
            if not count or not count.isdecimal():
                raise ValueError(f"Expected a nonnegative integer on line {reader.line_num}")
            rows.append([row["segment"], row["answer"], int(count)])
    return rows


def build_page(rows, title, group_label, note, *, compare=False):
    overview = "Compare groups" if compare else "All groups"
    body = f"""
    <main class="shell">
      <header>
        {EDSL_BRAND_HTML}
        <h1>{escape(title)}</h1>
        <div class="subtitle">{escape(note)}</div>
      </header>
      <section class="panel" aria-label="Answer distribution">
        <div class="toolbar">
          <label>{escape(group_label)}
            <select id="group" class="btn" data-view="{'compare' if compare else 'pooled'}">
              <option value="">{overview}</option>
            </select>
          </label>
          <label>Sort by
            <select id="sort" class="btn">
              <option value="count">Most responses</option>
              <option value="name">Answer A–Z</option>
            </select>
          </label>
          <input id="search" class="search" type="search" placeholder="Find an answer" aria-label="Find an answer">
          <button id="reset" class="btn">Reset</button>
        </div>
        <div class="summary">
          <span id="base" role="status"></span>
          <button id="download" class="btn">Download CSV</button>
        </div>
        <div class="results" tabindex="0" role="region" aria-label="Answer shares">
          <table aria-label="Share of responses"><thead><tr></tr></thead><tbody></tbody></table>
        </div>
        <template id="share">
          <div class="share">
            <div class="track" aria-hidden="true"><div class="bar"></div></div>
            <span class="percent"></span>
          </div>
        </template>
        <noscript>Enable JavaScript to explore the responses.</noscript>
      </section>
    </main>"""
    return render_standalone_html(
        title=title,
        data_variable="ROWS",
        data=rows,
        body=body,
        extra_css=CSS,
        script=SCRIPT,
    )


CSS = """
.shell { max-width: 900px; padding-top: 6vh; overflow-wrap: anywhere; }
header { gap: 16px; padding-bottom: 24px; }
.subtitle { margin: 0; font-size: 15px; line-height: 1.5; }
.toolbar { justify-content: flex-start; padding: 18px; }
label { font-size: 14px; font-weight: 600; max-width: 100%; }
select { max-width: 100%; margin-inline-start: 4px; font: inherit; }
button, .search { font-size: 14px; }
.search { min-width: min(100%, 160px); }
.summary { display: flex; align-items: center; gap: 12px; padding: 14px 18px; }
#base { flex: 1; font-weight: 650; color: var(--accent); }
.results { overflow: auto; max-height: 70vh; }
.matrix { table-layout: fixed; }
.matrix th, .matrix td { width: auto; text-align: center; padding: 12px 8px; white-space: normal; }
.matrix :is(th, td):first-child { width: 120px; position: sticky; left: 0; text-align: left; padding-left: 16px; }
.matrix th:first-child { z-index: 3; }
.matrix td:first-child { background: var(--panel); }
.matrix th { font-size: 14px; }
.matrix th span { display: block; margin-top: 5px; font-weight: 400; }
.matrix td { border-right: 1px solid var(--line); }
.matrix td:last-child { border-right: 0; }
table { font-size: 15px; font-variant-numeric: tabular-nums; }
td, th { padding: 14px 20px; vertical-align: middle; }
:where(table:not(.matrix)) td:first-child { width: 32%; }
:where(table:not(.matrix)) :is(th, td):last-child { text-align: right; width: 1%; white-space: nowrap; }
tbody tr:last-child td { border: 0; }
.share { display: flex; align-items: center; gap: 10px; text-align: right; }
.track { flex: 1; background: var(--accent-soft); height: 12px; border-radius: 3px; }
.bar { background: var(--accent); height: 100%; border-radius: inherit; }
.percent { width: 7ch; }
@media (max-width: 540px) {
  .toolbar { align-items: stretch; flex-direction: column; }
  label { display: grid; gap: 6px; min-width: 0; }
  select { margin: 0; min-width: 0; }
  .summary { font-size: 14px; }
  th, td { padding: 12px 8px; }
  table { font-size: 14px; }
  .long-answers thead { position: absolute; clip-path: inset(50%); }
  .long-answers tbody { display: block; }
  .long-answers tr { display: grid; grid-template-columns: 1fr 6rem; }
  .long-answers td { width: auto; padding: 10px 16px; }
  .long-answers td:first-child {
    grid-column: 1 / -1; padding-bottom: 0; border: 0; line-height: 1.45;
  }
  .long-answers td:last-child::before { content: "n = "; }
}
"""

SCRIPT = r"""
const group = document.querySelector("#group");
const sort = document.querySelector("#sort");
const search = document.querySelector("#search");
const download = document.querySelector("#download");
const table = document.querySelector("table");
const tbody = table.tBodies[0];
const percent = new Intl.NumberFormat("en", {style: "percent", minimumFractionDigits: 1});
const numeric = ROWS.every(([, answer]) => answer.trim() && Number.isFinite(Number(answer)));
if (numeric) sort.querySelector('[value="name"]').textContent = "Lowest answer first";
const longAnswers = ROWS.some(([, answer]) => answer.length > 24);
const segments = [...new Set(ROWS.map(row => row[0]))];
for (const name of segments) group.add(new Option(name, name));

function addBar(row, n, total) {
  const share = row.insertCell();
  share.append(document.querySelector("#share").content.cloneNode(true));
  share.querySelector(".bar").style.width = (100 * n / total) + "%";
  share.querySelector(".percent").textContent = percent.format(n / total);
  row.insertCell().textContent = n.toLocaleString("en");
}

function render() {
  const compare = group.dataset.view === "compare" && !group.value;
  const columns = (compare ? segments : [group.value]).map(name => ({
    name, total: 0, counts: new Map()
  }));
  const byName = new Map(columns.map(column => [column.name, column]));
  const counts = new Map();
  let total = 0;
  for (const [segment, answer, n] of ROWS) {
    if (group.value && segment !== group.value) continue;
    const column = compare ? byName.get(segment) : columns[0];
    column.total += n;
    column.counts.set(answer, (column.counts.get(answer) || 0) + n);
    counts.set(answer, (counts.get(answer) || 0) + n);
    total += n;
  }

  // Searching hides answer labels without changing the denominator.
  const query = search.value.trim().toLowerCase();
  const entries = [...counts].filter(([a]) => a.toLowerCase().includes(query));
  entries.sort(([a, x], [b, y]) =>
    (sort.value === "count" && y - x) || (numeric ? Number(a) - Number(b) : a.localeCompare(b))
  );
  table.classList.toggle("matrix", compare);
  table.classList.toggle("long-answers", !compare && longAnswers);
  table.style.minWidth = compare ? (120 + columns.length * 116) + "px" : "";
  const head = table.tHead.rows[0];
  head.replaceChildren();
  function heading(text, base) {
    const th = document.createElement("th");
    th.scope = "col";
    th.textContent = text;
    if (base !== undefined) {
      const size = document.createElement("span");
      size.textContent = "n = " + base.toLocaleString("en");
      th.append(size);
    }
    head.append(th);
  }
  heading("Answer");
  if (compare) {
    for (const c of columns) heading(c.name, c.total);
  } else {
    heading("Share");
    heading("Count");
  }
  tbody.replaceChildren();
  table.hidden = download.disabled = !total || !entries.length;
  const base = document.querySelector("#base");
  base.textContent = !total ? "No responses in this group."
    : !entries.length ? "No matching answers."
    : total.toLocaleString("en") + (total === 1 ? " response" : " responses")
      + (compare ? " · Share within each group" : "");
  if (table.hidden) return;

  const csv = [["segment", "answer", "n", "total", "share"]];
  for (const [answer, n] of entries) {
    const row = tbody.insertRow();
    row.insertCell().textContent = answer;
    for (const c of columns) {
      const count = c.counts.get(answer) || 0;
      const share = c.total ? count / c.total : null;
      csv.push([c.name, answer, count, c.total, share ?? ""]);
      if (!compare) {
        addBar(row, n, total);
        continue;
      }
      const cell = row.insertCell();
      cell.textContent = share === null ? "—" : percent.format(share);
      cell.title = c.total ? count + " of " + c.total : "No responses";
      if (share === null) {
        cell.style.background = "var(--bg)";
      } else if (share >= 0.7) {
        cell.style.background = "var(--accent)";
        cell.style.color = "white";
      } else {
        cell.style.background = `color-mix(in srgb, var(--accent) ${share * 85}%, white)`;
      }
    }
  }
  download.onclick = () => saveCSV(csv);
}

function saveCSV(rows) {
  function quote(value) {
    let text = String(value);
    // Keep potentially active spreadsheet cells as literal text.
    if (/^\s*[=+@-]/.test(text) && !Number.isFinite(Number(text))) text = "'" + text;
    return '"' + text.replaceAll('"', '""') + '"';
  }
  const csv = rows.map(row => row.map(quote).join(",")).join("\r\n");
  const link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob([csv], {type: "text/csv;charset=utf-8"}));
  link.download = "answer-shares.csv";
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

group.onchange = sort.onchange = render;
search.oninput = render;
document.querySelector("#reset").onclick = () => {
  group.selectedIndex = sort.selectedIndex = 0;
  search.value = "";
  render();
};
render();
"""


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("counts", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--title", required=True)
    parser.add_argument("--group-label", default="Group")
    parser.add_argument("--note", required=True, help="Source, unit and exclusions")
    parser.add_argument(
        "--compare", action="store_true",
        help="Compare groups with the same answer options. Absent counts mean zero.",
    )
    args = parser.parse_args()
    if args.output.resolve() == args.counts.resolve():
        parser.error("Choose a separate output file")
    page = build_page(
        read_counts(args.counts), args.title, args.group_label, args.note, compare=args.compare
    )
    args.output.write_text(page, encoding="utf-8")
