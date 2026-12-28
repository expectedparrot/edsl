---
name: edsl-paper-scans
description: Print a quiz, test or questionnaire from an EDSL Job as reusable paper forms, one version per scenario, then read scanned or photographed copies into local EDSL Results without Coop or Humanize. Covers photocopied handouts, name lines, bubble and X-scale reading, brackets, drawing digitization, vision-model transcription of handwriting and a Humanize review survey for what remains.
tags: [edsl, paper, pdf, scans, quiz, grading, results, offline]
---

# Read paper scans into Results locally

Use this when someone wants Results from paper without creating a Humanize survey. A teacher printing 20 identical copies of a quiz is the typical case. For QR phone uploads, numbered packets, duplicate detection or online continuation, use `edsl:edsl-human-survey-paper` instead.

Install `edsl[paper]`. Nothing is uploaded unless a vision model is asked to read handwriting.

Human time is the scarce resource. The reader decides every clear mark itself and records the decision in the answer's comment. A vision model reads handwriting. People see only real conflicts the model could not settle.

## Print

Build a Job from a survey and, optionally, a ScenarioList. Each scenario becomes one printed version with its values filled in. Do not attach agents: the people completing the forms are the respondents. A Survey file prints as one version.

Before printing, ask the user two things if they have not said:

- Should each page have a write-in line for the taker's name (`name_label`, such as "Student name")? A quiz usually wants one; an anonymous questionnaire does not.
- Should a vision model read handwriting (`--transcribe-model`)? Crops of answers then go to that provider, each request is charged, and the form prints a notice that AI may read it. Without a model, handwriting needs a person.

```bash
echo '{"survey": {"paper": {"style": {"name_label": "Student name"}}}}' > paper.json
ep jobs export-pdf quiz.ep --title "Unit 3 quiz" --schema paper.json --transcribe-model gpt-4o -o quiz.pdf
```

The header shows the Expected Parrot mark, the name line if requested, and the QR code. A question that asks for a plot should use `QuestionDrawing` with `background="cartesian"`, `x_range`, `y_range` and axis labels so the axes are printed; leave `background="blank"` for free drawing ("Draw a clown"). `initial_lines` print as dashed starting lines on these locally read forms and are not read back as answers.

Read `warnings` and look at the PDF before printing. Wording must be fixed: scenario fields can be piped, earlier answers cannot. Every question must be printable. Keep `quiz.pdf` and `quiz.ep` unchanged. Editing either changes the form identifier, and scans of the old printout are then rejected.

The forms are reusable. Photocopy each version as often as needed. Each complete scanned copy becomes one Result, so the same sheet scanned twice also counts twice. Print at 100% and keep the four corner marks.

## Read

```bash
ep jobs read-scans quiz.ep scans.pdf --form quiz.pdf --review-survey review-survey.ep --report review.json -o results.ep
```

Scan one sheet per page as PDF, JPEG, PNG or WebP. A page 1 starts a copy and its other pages must follow in order. Check `data.rejected` for unread pages: missing corners, another form, an incomplete copy or out-of-order pages.

`--form` supplies the title, schema and transcription model the form was printed with (`--no-transcribe` turns the model off).

- Circles, an X on a scale and brackets are read automatically. A slider snaps to its printed step. A bracket leg keeps where it touches the line, to a tenth of a tick, since the instructions give no step.
- A light fill, an erased second circle, a mark nearly midway on a scale and a marked question that routing skips are decided and noted in the comment, not flagged.
- Drawings are digitized into strokes in plot units. Printed grids, axes and starting lines are subtracted first.
- Handwriting and the name line go to the transcription model. The name becomes `agent.paper_name`.

`data.needs_people` counts what is left: two equally dark circles, illegible handwriting, a model reply that does not fit the question, or proofreading passages. `data.review` lists those by copy. Settle them with the saved review survey in Humanize, or as described in [reviewing flagged fields](references/review.md). Report `needs_people` to the user; do not settle real conflicts yourself.

## Results

One row per copy. `scenario.*` holds the version's scenario plus `paper_version` and `paper_scan` (file and page of each sheet). `question_text.*` is the printed wording. Skip rules are replayed from the marks. A blank answer is `None` and does not block the copy. `comment.*` explains each decision. `agent.paper_model_read` lists fields a model read, `agent.paper_reviewed` those a person settled and `agent.paper_needs_review` copies with something still open. For analysis see `edsl:edsl-results`.

In Python:

```python
job.to_pdf("quiz.pdf", title="Unit 3 quiz", transcribe_model="gpt-4o")
report = {}
results = job.read_scans(["scans.pdf"], title="Unit 3 quiz", transcribe_model="gpt-4o", report=report)
report["needs_people"], report["review_survey"]  # review_survey is None when nothing is left
```

For question types and paper layouts (sliders, brackets, grids, digit bubbles) see `edsl:edsl-human-survey-paper`.

Once ambiguous marks are resolved, use `edsl:edsl-results-scoring` to grade the saved Results with a separate answer key.
