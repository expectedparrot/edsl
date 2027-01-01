---
name: edsl-interactive-html-pages
description: Build a one-off interactive HTML page or dashboard for exploring EDSL results and other research data. Use for Expected Parrot branded visualizations, searchable tables, CSV downloads, heatmaps, scatterplots and time series with JavaScript controls and embedded data that open without a server.
metadata:
  tags: [edsl, html, interactive, visualization, tables, charts]
---

# Build an interactive HTML page with Expected Parrot branding

Deliver one `.html` file the reader can double-click. Make the first view answer the research question and let the reader change the comparison. For a written report with static HTML or PDF export, use `edsl:edsl-reports`. For code that runs while a respondent takes a survey, use `edsl:edsl-human-survey-javascript`.

## Choose the view from the research question

Identify the unit of observation, the comparison and the decision a reader wants to make. Design the first view around that comparison. Use the starter below when counts and shares answer the question. For other tasks, reuse its Expected Parrot shell and replace the data and rendering code.

| Reader’s question | Starting view | Useful interaction |
| --- | --- | --- |
| Which answers differ across treatments? | Put groups side by side with a common scale. Use grouped bars for a few groups or a labeled heatmap of within-group shares for many. | Select a group to inspect counts. Keep denominators visible. |
| How do two measures relate? | Scatterplot of paired observations with units on both axes. Check the join keys and the number of complete pairs. | Brush a region to see the matching rows. Show a count when points overlap. |
| Where do distributions differ? | Align histograms on identical bin edges or compare empirical cumulative distributions. Label counts or proportions. | Select cohorts and show each sample size and median. |
| What changed over time? | Plot observations in date order on a time axis. Preserve gaps where waves are missing. | Choose a date range or series and show exact values in a table. |
| Which records need review? | Searchable, sortable table with stable IDs and the fields needed to decide. | Filter by status and download the matching rows as CSV. |

For example, to see how prompting affects number choices, put each number on a row and each prompt in a column. For a reader asking whether two models picked the same number on the same trial, use paired observations instead. Marginal counts lose that pairing.

## Build an answer distribution or comparison

Adapt the [answer share builder](scripts/answer_shares.py) in the study directory. It makes a searchable, sortable table with bars or a comparison heatmap. The reader needs only a browser. To get a fresh copy from the CLI, run the following in a new directory and check the exit code.

```bash
ep skills show edsl-interactive-html-pages --script scripts/answer_shares.py > build_page.py
```

For saved Results, inspect the fields and outcomes first. This example uses one categorical answer per interview and mutually exclusive time periods. Substitute the actual fields, eligibility rule and labels. Check JSON `status` and `warnings` after each command.

```bash
ep validate --file results.ep
ep results sql results.ep --describe
ep results outcomes results.ep --question how_feeling
ep results sql results.ep --query "SELECT coalesce(nullif(trim([scenario.period]), ''), '(Missing period)') AS segment,
  [answer.how_feeling] AS answer, COUNT(*) AS n
  FROM self WHERE trim([answer.how_feeling]) <> ''
  GROUP BY 1, 2 ORDER BY 1, 2" -o counts.csv
```

Run with the Python interpreter that has EDSL installed (see `ep info` → `data.installation.python_executable`).

```bash
python build_page.py counts.csv mood.html --title "How are respondents feeling?" \
  --group-label "Time of day" --note "Example study · One response per interview, excluding blank answers."
```

The input CSV contains `segment,answer,n`. Omit subtotal rows. The query groups null and blank periods under `(Missing period)` so valid answers still count toward the overall total. Choose a label distinct from the recorded periods.

The default view pools counts. To open with a heatmap, add `--compare` to the build command. Each column uses its own denominator. Use this option only when groups share the same answer choices and an absent count means zero. A group with zero responses shows dashes. If choices varied by respondent, compute eligible bases per cell and distinguish unavailable options from zero selections.

Searching the starter hides answer labels and preserves the original percentages. Download CSV follows the visible answers in sort order, with counts, denominators and unrounded shares from 0 to 1. For a custom record table, export all filtered rows across pages. Quote CSV fields and guard against spreadsheet formulas in untrusted text.

For weighted estimates, multiple selections or repeated measures, define the denominator before adapting the calculation. See `edsl:edsl-results` for exports and `edsl:edsl-results-validation` for coverage.

## Adapt the design and controls

- Keep the Expected Parrot header on every page. Use `EDSL_BRAND_HTML` inside the header and `render_standalone_html` from `edsl.base.html_artifacts` as in the builder. Reuse the system fonts, white panels, green `var(--accent)` and `var(--accent-soft)`. For canvas charts read the color with `getComputedStyle(document.documentElement).getPropertyValue("--accent").trim()`.
- Pick controls that change the analysis, such as a wave selector for a trend or a model selector for a comparison. Label units, source, exclusions and the current sample size. Pair graphics with visible values or a table so readers can inspect exact numbers without hovering.
- Use one render function. Filter the embedded records, compute summaries, then update the count, chart and table together. Sort numeric values before formatting them. Paginate long tables after computing the chart over all matching rows. Provide a reset and a clear empty state.

## Keep the file portable

- Generate the page from the complete saved input. SQL previews can truncate. Embed only the fields and level of detail readers may see. Anyone with the file can inspect every embedded row, including hidden ones. Prefer aggregates when they support the controls.
- Pass records via the renderer’s `data` argument. Keep code and HTML templates separate from data. Escape text inserted into HTML in Python and use `textContent` for dynamic labels and cells in JavaScript. Inline page CSS and JavaScript. Avoid fetching sibling CSV or JSON files from `file://`.
- Native controls and CSS or inline SVG work offline. When network access is acceptable, consider Plotly for zooming, linked selections and interactive distributions, or Tabulator for large searchable grids with CSV export. Pin the full version of the browser build on an HTTPS CDN, including matching CSS for the grid. Render a native table first, then enhance it on library load. Keep it usable if the CDN fails. State which features require the network. Third-party scripts can read the data. For sensitive or fully offline pages, keep dependencies inline and make no external requests.

## Check the handoff

Open the HTML alone via `file://`. Check a narrow screen, keyboard controls, filtering, sorting, reset and the browser console. Compare initial and filtered totals against the source. Check the CSV against the filtered view and verify a zero or missing cell where applicable. Block network access to verify offline behavior or the CDN fallback. Give the reader the HTML path, what they can explore and any network requirement. Keep the builder and query with the analysis for revisions.
