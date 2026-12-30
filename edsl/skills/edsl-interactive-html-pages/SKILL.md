---
name: edsl-interactive-html-pages
description: Build a one-off interactive HTML page or dashboard for exploring EDSL results and other research data. Use for Expected Parrot branded visualizations, sortable tables, filters and charts with JavaScript controls and embedded data that open without a server.
metadata:
  tags: [edsl, html, interactive, visualization, tables, charts]
---

# Build an interactive HTML page with Expected Parrot branding

Deliver one `.html` file the reader can double-click. Make the first view answer the research question and let the reader change the comparison. For a written report with static HTML or PDF export, use `edsl:edsl-reports`. For code that runs while a respondent takes a survey, use `edsl:edsl-human-survey-javascript`.

## Start with a working page

Adapt the [answer share builder](scripts/answer_shares.py) in the study directory. It makes a filterable bar chart inside a sortable table. The reader needs only a browser. To get a fresh copy from the CLI, run the following in a new directory and check the exit code.

```bash
ep skills show edsl-interactive-html-pages --script scripts/answer_shares.py > build_page.py
```

For saved Results, inspect the fields and outcomes first. This example uses one categorical answer per interview and mutually exclusive time periods. Substitute the actual fields, eligibility rule and labels. Check JSON `status` and `warnings` after each command.

```bash
ep validate --file results.ep
ep results sql results.ep --describe
ep results outcomes results.ep --question how_feeling
ep results sql results.ep --query "SELECT [scenario.period] AS segment,
  [answer.how_feeling] AS answer, COUNT(*) AS n
  FROM self WHERE trim([answer.how_feeling]) <> ''
  GROUP BY 1, 2 ORDER BY 1, 2" -o counts.csv
```

Run with the Python interpreter that has EDSL installed (see `ep info` → `data.installation.python_executable`).

```bash
python build_page.py counts.csv mood.html --title "How are respondents feeling?" \
  --group-label "Time of day" --note "Example study · One response per interview, excluding blanks."
```

The builder also accepts a prepared CSV with `segment,answer,n` columns. It sums counts across segments for the initial view. Omit subtotal rows and label missing groups explicitly. For weighted estimates, multiple selections or repeated measures, define the denominator before adapting the calculation. See `edsl:edsl-results` for exports and `edsl:edsl-results-validation` for coverage.

## Adapt the design and controls

- Keep the Expected Parrot header on every page. Use `EDSL_BRAND_HTML` inside the header and `render_standalone_html` from `edsl.base.html_artifacts` as in the builder. Reuse the system fonts, white panels, green `var(--accent)` and `var(--accent-soft)`. For canvas charts read the color with `getComputedStyle(document.documentElement).getPropertyValue("--accent").trim()`.
- Pick controls that change the analysis, such as a wave selector for a trend or a model selector for a comparison. Label units, source, exclusions and the current sample size. Pair graphics with visible values or a table so readers can inspect exact numbers without hovering.
- Use one render function. Filter the embedded records, compute summaries, then update the count, chart and table together. Sort numeric values before formatting them. Paginate long tables after computing the chart over all matching rows. Provide a reset and a clear empty state.

## Keep the file portable

- Generate the page from the complete saved input. SQL previews can truncate. Embed only the fields and level of detail readers may see. Anyone with the file can inspect every embedded row, including hidden ones. Prefer aggregates when they support the controls.
- Pass records via the renderer’s `data` argument. Keep code and HTML templates separate from data. Escape text inserted into HTML in Python and use `textContent` for dynamic labels and cells in JavaScript. Inline page CSS and JavaScript. Avoid fetching sibling CSV or JSON files from `file://`.
- Native controls and CSS or inline SVG work offline. For a richer chart or grid, a version-pinned HTTPS CDN browser build is fine when network access is acceptable. Load it independently of the table, draw on load and keep the table usable if loading fails. Third-party scripts can read the data. For sensitive or fully offline pages, keep dependencies inline and make no external requests.

## Check the handoff

Open the HTML alone via `file://`. Check a narrow screen, keyboard controls, filtering, sorting, reset and the browser console. Compare initial and filtered totals against the source. Block network access to verify offline behavior or the CDN fallback. Give the reader the HTML path, what they can explore and any network requirement. Keep the builder and query with the analysis for revisions.
