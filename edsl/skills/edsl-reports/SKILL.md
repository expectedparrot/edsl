---
name: edsl-reports
description: Write a report, memo, article or write-up of a study as a folder of Markdown and figures, optionally with the data and code to reproduce it, then view it as HTML or PDF or push it to Expected Parrot. Use when the user asks for a report, summary document or something to share about their results.
tags: [edsl, reports, writing]
---

# Write a report

For a standalone page with interactive tables, filters or charts, use `edsl:edsl-interactive-html-pages`. For a written report, make a folder of Markdown files. The Markdown is the report. Static HTML, PDF and the page on Expected Parrot are all made from it. Do not hand-write an HTML page or publish the report as an artifact in the host app unless the user asks for that.

## Choose what goes in the folder

| Kind | Contents |
| --- | --- |
| Writing only | `report.md` and the images it shows in `figures/` |
| Reproducible | The same, plus `data/` (the `.ep` files), `code/` (the scripts that make every figure and number), `tables/` (the numbers they compute) and a line saying how to run them |

Make it reproducible when the report contains numbers or charts from saved results, unless the user wants only the writing. Tell the user which kind you made. Data can include what respondents wrote or who they are, so ask before pushing `data/` from human respondents.

```
transit-report/
  report.md
  filetree.json
  figures/ratings.png
  data/results.ep
  tables/ratings.csv
  code/make_figures.py
```

`filetree.json` sets the title and summary on Expected Parrot:

```json
{"entry": "report.md", "title": "Transit study", "summary": "What commuters want from the new route.", "featured": ["code/", "data/"]}
```

## Write it

- Start `report.md` with `# Title`, using the same title as `filetree.json`. Do not use YAML front matter, which shows as text on Expected Parrot.
- Open with the answer in a few sentences. Follow with the evidence, then the method and its limits.
- Use standard Markdown: headings, tables, lists, footnotes and captioned images. Raw HTML can disappear from the PDF. Put table captions in the text above the table.
- Save charts as PNG files from a script. Give each one a caption that states what it shows. Use relative paths, since the export refuses images that are not in the folder:

  ```markdown
  ![Most riders prefer the express route.](figures/ratings.png)
  ```

- Edit `report.md` by hand. Scripts write only to `figures/` and `tables/`, never to `report.md`, so rerunning them cannot overwrite the user's edits.
- Compute every number from the saved files with `ep results sql` or a script. Do not type in numbers from memory.
- Before you score or summarize, run `ep results outcomes results.ep`. Its `failure_reasons` say why answers failed. Report failed or blank answers and leave them out of accuracy figures. If you replaced any with a rerun, say so.
- State the sample size, the models or respondents, the date, and who wrote the questions.

For a reproducible report, run the code from the report folder in a fresh copy before you share it, and check that it gives the same figures. Then check every number in `report.md` against its output.

## View it

```bash
ep file-trees create transit-report -o transit-report.ep -m "First draft"
ep file-trees export transit-report.ep --source report.md --output-dir exports/
```

This writes `report.html`, `report.pdf` and a Markdown copy with the images inside it, so each file can be sent alone. For one format, or if the PDF fails because its browser is missing, use `-o exports/report.html`. The error gives the command that installs the browser. Keep `exports/` and the `.ep` file outside the report folder. Look at the result yourself, checking that every figure appears and no table is cut off. Then open the HTML for the user, or give them its full path.

To revise, edit the Markdown and run both commands again. The `.ep` file keeps every version.

## Share it

```bash
ep push transit-report.ep --visibility unlisted --description "Transit study report"
```

Ask before pushing. `private` is for the user alone, `unlisted` is for anyone with the link, and `public` can also be found by others. Everything in the folder is shared, data and code included. Give the user the returned `alias_url`. Pushing again updates the same page. For live survey and results cards inside the report, see `edsl:edsl-file-trees`.
