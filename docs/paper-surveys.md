# Paper surveys

Install the `paper` extra for local PDF export. A proof does not create a survey on Coop or enable uploads.

```python
from edsl import Coop, QuestionYesNo, QuestionFreeText, QuestionLinearScale, Survey

survey = Survey([
    QuestionYesNo(question_name="attended", question_text="Did you stay for the discussion?"),
    QuestionFreeText(question_name="discussion", question_text="What did the discussion add?"),
    QuestionLinearScale(
        question_name="rating", question_text="How useful was the talk?",
        question_options=[1, 2, 3, 4, 5], option_labels={1: "Not useful", 5: "Very useful"},
    ),
])
survey.add_rule("attended", "{{ attended.answer }} == 'No'", "rating")
proof = survey.to_pdf("proof.pdf", title="Seminar feedback")
```

Read any warnings and check the printed instructions. Simple skip, jump and stop conditions use the printed question numbers. Complex rules can require a manual explanation. If there is no printable prefix, only a local proof with write-in space is available.

## Decide how to collect the paper

Set `survey.paper.print_defaults.collection_mode` in the Humanize schema or pass `--collection-mode` to `ep humanize schema create`, `ep surveys export-pdf` or `ep humanize paper create`. Both `Survey.to_pdf` and `Coop.create_paper_form` accept the same keyword. One QR serves the scanner and, where applicable, the participant's phone.

| Mode | What the participant sees | Phone uploads |
| --- | --- | --- |
| `proctor` (default) | Hand the paper to the organizer | Off |
| `self_upload` | Scan to upload | On |
| `either` | Upload a photo or hand in the paper | On |

The organizer can scan in every mode. When people can do either, prefer one numbered packet per person to catch duplicates. A reusable sheet can be counted twice. The proctor-only QR is smaller unless the participant needs it to continue online.

```bash
ep surveys export-pdf survey.ep --collection-mode proctor --collection-instructions "Leave your form in the box by the exit." -o proof.pdf
ep humanize paper create UUID --collection-mode either --packets 30 -o forms.pdf
```

Use `survey.paper.print_defaults.collection_instructions` for up to 100 characters of custom return text. Check the fit and wording on a proof. This overrides the body on cards and sheets, while preserving the heading and any required continuation directions.

## Print and read scans locally from a Job

To get Results from paper without Coop, print a Job with `ep jobs export-pdf` and read the scans with `ep jobs read-scans`. Install the `paper` extra. Each scenario becomes one printed version. The forms are reusable, so 20 photocopies of one version scanned give 20 Results. The Job must not contain agents.

```bash
ep jobs export-pdf quiz.ep --title "Unit 3 quiz" --schema paper.json --transcribe-model gpt-4o -o quiz.pdf
ep jobs read-scans quiz.ep scans.pdf --form quiz.pdf --review-survey review-survey.ep -o results.ep
```

Set `survey.paper.style.name_label` (such as "Student name") in `paper.json` to print a name line on every page. Circles, X marks on scales and brackets are read automatically, and drawings are digitized into strokes. Clear but imperfect marks are decided and explained in each answer's comment. With `--transcribe-model`, which prints an AI notice on the form, a vision model reads handwriting and the name (`agent.paper_name`). Only real conflicts stay `None` and are counted in `data.needs_people`; `--review-survey` saves a Job that people can take in Humanize, and its responses go back in with `--readings`. `--corrections` overrides everything. In Python use `job.to_pdf(...)` and `job.read_scans(...)`. See `ep skills show edsl-paper-scans`.

## Collect paper and web responses together

Use a running Coop server with paper collection enabled. Creating a live form stores a fixed layout for an existing Humanize survey. Use the registered PDF when collecting responses.

```python
coop = Coop()
live = survey.humanize(human_survey_name="Seminar feedback")
uid = live["uuid"]
form = coop.create_paper_form(uid, "handout.pdf", collection_mode="self_upload")
```

To tell print runs apart, pass `name="Week 6 course evaluation"`, or `--name` to `ep humanize paper create`. Each name must be unique within the survey and can have up to 100 characters. Without one, the print run is named by its paper size and date. Rename it later on **Collect**, with `coop.rename_paper_form(uid, form["uuid"], "Front desk")` or with `ep humanize paper rename SURVEY_UUID "Front desk" --form FORM_UUID`. Earlier responses show the new name too. In the results, `agent.collector_name` has the name of the print run each paper response came from.

Keep the survey active until every sheet is in. A paused survey refuses scans and phone photos, so resume it before uploading.

Enable phone upload only if participants should submit their own sheets. Otherwise leave it off and scan the stack yourself. The printed identifier tells Coop which template to read. A second photo of a reusable single page can be counted again.

```python
from uuid import uuid4

idempotency_key = str(uuid4())  # Keep this value for retries of this same upload.
upload = coop.upload_paper_scan(uid, form["uuid"], "stack.pdf", idempotency_key=idempotency_key)
uploads = coop.get_paper_uploads(uid, form["uuid"])
```

Open **Responses → Review now** to resolve unclear marks and transcribe handwriting. Each accepted sheet or complete packet becomes one response. Retrieve them with the same call as web responses.

```python
results = coop.get_human_survey_responses(uid)
results.select("agent.collection_interface", "answer.rating", "answer.discussion")
```

Live forms require an anonymous survey with fixed wording and option order. The extended fields below require matching EDSL and Coopr versions. Review warnings before printing. Preserve the four corner marks. Upload a JPEG, PNG, WebP or PDF with one complete sheet per page, up to 50 pages and 32 MB per file. The phone link accepts one image up to 10 MB.

## Which questions can go on paper?

For a decision table by research goal, Python class and response layout, run `ep skills show edsl-human-survey-paper --reference references/questions.md`. The guide includes a complete bracket example and distinguishes supported marks from gestures that still need interpretation.

Run `python examples/paper_question_gallery.py` from the repository root for a local PDF showing all 32 supported types and additional layouts.

For a print-and-scan exercise, run `python examples/paper_library_test.py paper-library-test` and print `library-test.pdf`. The script saves the blank survey package and matching layout in the same directory. The form is for offline testing and has no registered upload link.

| Questions | What to print and review |
| --- | --- |
| `multiple_choice`, `yes_no`, `likert_five`, `linear_scale`, `dropdown` | Mark one answer. A dropdown expands into a list of up to 20 options. |
| `checkbox`, `top_k` | Mark several answers. Top K requires exactly K distinct choices. |
| `matrix`, `checkbox_matrix`, `matrix_with_text` | Mark one or several choices per fixed row. Only the designated text rows have comment lines. |
| `drawing`, `side_by_side` | Draw in the frame or complete the mixed table. See the layout options below. |
| `rank` | Mark each rank once, starting at 1. Leave unranked options blank. Per-choice extra fields need the browser. |
| `multiple_choice_with_other`, `checkbox_with_other` | Mark the custom choice and write its value. Separate several custom answers with commas. |
| `free_text`, `markdown`, `list` | Write text, literal Markdown or one item per numbered line. An unbounded list has five lines or its minimum count if higher. |
| `edit` | Mark the printed passage and use the lines below it for longer revisions. |
| `numerical`, `numerical_range` | Write a number or both endpoints. For a nonnegative integer you can use the digit grid below. |
| `date`, `date_time`, `email`, `url` | Use the printed format. For a date and time, supply the local time and UTC offset separately. |
| `budget`, `distribution`, `demand` | Complete every row, including zeroes. Enter distributions as percentages totaling 100. Results store probabilities totaling 1. |
| `dict`, `extract`, `pydantic` | Use a flat record of strings, numbers, booleans or simple lists. Nested objects and unsupported schemas need another collection method. |
| `survey_message` | Read the message and continue. A reached message records `continued` without a mark. |

Live forms don't accept `extract`, `markdown`, `matrix_with_text` or `pydantic`. Use those only for local proofs and forms read with `ep jobs read-scans`. For a live form, choose `dict` for named fields, `free_text` for Markdown, or a `matrix` with a separate `free_text` question.

A grid supports up to 12 columns, a list up to 20 lines and a distribution up to 20 outcomes. Each question must also fit the chosen page. Use Letter or A4 for long prompts or wide grids. Resolve dynamic content before printing. Inspect the proof and check which questions move online. A paper layout does not add a web widget for types that lack one.

### Choose writing space and scales

For a math question named `work`, keep the answer as free text and print square grid paper. The number of writing lines sets the height of the space. Use `lines` to switch back to ruled paper.

```bash
ep humanize schema create --survey survey.ep --paper-layout work=grid --writing-lines work=6 -o settings.json
ep surveys export-pdf survey.ep --schema settings.json -o proof.pdf
```

The Python and HTTP interfaces use the same Humanize schema. Include only names from your survey.

```json
{
  "questions": {
    "work": {"paper": {"layout": "grid", "writing_lines": 6}},
    "contact": {"paper": {"layout": "phone"}},
    "score": {"format": {"type": "slider", "min": 0, "max": 100, "step": 5}},
    "interval": {"paper": {"min": 0, "max": 10, "step": 1}},
    "priorities": {"paper": {"layout": "boxes"}},
    "forecast": {"paper": {"layout": "histogram"}}
  }
}
```

- Free text supports `grid`, `lines`, `boxes` for one character per box, and `phone` for an international number with a leading plus. Phone numbers remain text. Reviewers transcribe math and handwriting from the scan.
- Email, URL, date and budget default to boxes. Choose `lines` for long amounts or addresses. Email and URL use two rows by default. Increase `writing_lines` for more characters. Review punctuation and replace any `[unclear]` markers in requested AI drafts.
- Numerical sliders print a line by default. Draw one X with its center at the answer. The answer is the nearest allowed step, starting at the minimum. The last tick is the largest selectable value. An unclear mark, or one too close to halfway between two steps, goes to review. For very fine steps, choose `--paper-layout score=lines` to write the exact value. Use `--paper-layout score=bubbles` for up to 120 selectable circles when space permits. A digit grid takes precedence.
- To collect a range with one mark, use `--paper-layout window=bracket` on a bounded `QuestionNumericalRange`. Draw a bracket above the scale with each leg touching an endpoint. A single X means equal endpoints. The two review fields are minimum and maximum. The answer remains `{"min": 9.5, "max": 12.5}`. For half-hour steps on a 24-hour clock, set `questions.window.paper` to `{"layout":"bracket","min":8,"max":20,"step":0.5}`. Both bounds must be provided by the question or paper settings. Use a single-day window in increasing order.
- A numerical range with a slider under `paper` prints separate minimum and maximum lines. Add `"layout": "bubbles"` within that object for two bubble scales. Linear scales and five-point Likert questions retain bubbles by default. Choose `--paper-layout rating=x` to use the nearest labeled rating instead.
- Rank uses bubbles by default. With `boxes`, write the rank beside each selected item. Each rank must appear once.
- Distribution uses written percentages by default. The optional histogram uses one bubble per column in 10 percentage point steps. Include zeros. The total must be 100%. The filler and Results use fractions totaling 1.
- A side-by-side table mixes choice groups with text and number cells. Wide tables may need a larger page or online collection.
- Use a drawing question for coordinates. Each named curve gets its own plot. Locked reference lines (`initial_lines`) print as dashed lines on forms read with `ep jobs read-scans`, which subtracts the printed form; Coopr forms still require online collection for them. The local reader digitizes drawings into strokes in plot units, ordered left to right. Coopr sends drawings for review. Give a plotting question `background="cartesian"` with ranges and labels so the axes are printed.

### Proofreading a passage

Print `QuestionEdit.text_to_edit` with space above each line. Use a caret for an insertion, strike through a deletion, write replacement text above the line, mark a transposition with “tr” and write “STET” to cancel a correction. Write “OK” for an unchanged passage. The reviewer reads the whole scan and can start with the original text. Save the full revision in the answer, including unchanged words. Proofreading marks require human review, even when handwriting drafts are enabled.

### Reading numbers from bubbles

Set `questions.books.paper.digits` to a width from 1 to 12 for a numerical question named `books`. For example, with three digits, mark 0, 0 and 7 for seven. Use ordinary writing lines for negative numbers or decimals. The question's bounds still apply.

```python
from edsl import QuestionNumerical, Survey

books = QuestionNumerical(question_name="books", question_text="How many books?",
                          min_value=0, max_value=999)
settings = {"questions": {"books": {"paper": {"digits": 3}}}}
Survey([books]).to_pdf("books.pdf", humanize_schema=settings)
```

### Reviewing combined answers

The marked-copy filler takes the original question name and a logical answer. For example, supply a ranked list, a matrix object keyed by row, an allocation list in printed order, or a dictionary of probabilities. Review works one physical field at a time. For a multi-part question named `cost`, the form lists `cost.1`, `cost.2` and so on in printed order. Keep those exact keys when resolving a upload. Corrections are combined and validated against the original survey before routing. Results retain the original question name.

## Multi-page packets and handwriting

```python
run = coop.create_paper_form(
    uid, "class.pdf", packets=20, collection_mode="self_upload", transcribe_handwriting=True
)
print(run["packets"], run["page_count"])  # Number of sets, sheets per set
```

Print the PDF once. Give one numbered set to each participant. Sheets can arrive out of order and in separate uploads. The scanner checks each page identifier, rejects repeats and waits for every sheet before applying skip rules. Each question must fit on one sheet. Request up to 500 sets, with at most 50 sheets per set and 500 total. For a two-page exam with 300 people, create two runs of 150 and keep the scans for each run separate.

For a group uploading together, issue one numbered packet per person. Have participants open the QR link on their own sheet. Each numbered link has room for the pages in its packet. Reusable forms allow 60 phone photos per minute. A busy form asks the participant to keep the photo and retry.

With the default `packets=0`, a single-page form is reusable. A longer form, or one that continues online, needs a numbered packet for each person, so pass how many people will fill it in. To start every run with the same number, such as a class of 30, set `survey.paper.print_defaults.packets`. Generate a new run for additional sets. Keep sheets from different runs in separate uploads.

### Automatic handwriting and proofreading drafts

Enable `transcribe_handwriting=True` or `--transcribe-handwriting` before printing to disclose AI processing. Registration, phone uploads and default organizer uploads spend no transcription credits. In **Upload scans**, the owner can request drafts for the whole upload. Each successful draft costs EP credits. For proofreading, the model receives the printed source and the passage with the respondent’s marks. Other questions send only the relevant answer crop.

```bash
ep humanize paper upload SURVEY_UUID scans.pdf --form FORM_UUID --transcribe
ep humanize paper status SURVEY_UUID --form FORM_UUID
```

For a previous upload, or to retry remaining fields, use `ep humanize paper transcribe SURVEY_UUID --form FORM_UUID --upload UPLOAD_UUID --all`. In Python use `coop.upload_paper_scan(uid, form_uuid, "scans.pdf", transcribe=True)` or `coop.request_paper_upload_drafts(uid, form_uuid, upload_uuid)`. Saved drafts are skipped. For packets arriving across uploads, request drafts on the upload that completes the packet.

Pages can be reviewed as their drafts finish. `ep humanize paper review` leaves out the ones still being drafted, so check again until `queued` is false in `ep humanize paper status`. Each page waiting for review lists the answers that couldn't be drafted in `failed_drafts`, with the reason. No credits are charged for those, and you can request them again. In **Responses → Review now**, compare drafts with the scans, correct any errors and accept or discard each response. A draft never counts as an accepted response. You can also request one draft at a time or enter answers manually.

For an authenticated agent, choose a pending review and a question from its `handwriting_fields`. Use the upload UUID and zero-based index from that review.

```bash
ep humanize paper transcribe SURVEY_UUID --form FORM_UUID --upload UPLOAD_UUID --index 0 --question discussion
```

```python
receipt = coop.request_paper_draft(uid, form_uuid, upload_uuid, 0, question_name="discussion")
```

The receipt contains `draft`, `charged_minicredits` and `cached`. A repeat request for the same pending field returns its saved draft at no additional cost. Compare it with the scan and correct any mistakes before resolving the review.

## Continue with an online interview

Put the paper questions first. Coopr prints up to the first browser-only question, such as an interview, and keeps the remaining questions in their original order online. For example, to ask about a handwritten answer named `discussion`, add a `QuestionInterview` whose guide includes `The participant wrote {{ discussion.answer }}. Ask about one specific detail.` If the question is skipped, account for the missing answer in the guide.

The respondent scans the private QR, sends a photo of every sheet or hands the paper to staff, and selects **Continue online**. Save the link before returning the paper. The browser waits for any handwriting or ambiguous marks to be reviewed. A blank trailing section can be answered online. A stop rule can finish the survey entirely on paper. For independent sections the creator can enable `allow_online_first` to let staff scan later. Both sections must be received to produce a completed Result.

Use `survey.paper.modes` to require a printable question or move a printable question online. Run `ep skills show edsl-human-survey-paper` for the [paper survey skill](../edsl/skills/edsl-human-survey-paper/SKILL.md), including CLI examples, schema settings and Python calls.

```bash
ep surveys export-pdf survey.ep --fillable -o proof.pdf
ep surveys fill-pdf proof.pdf --answers answers.json -o marked.pdf
ep humanize paper create UUID --packets 30 --collection-mode self_upload -o forms.pdf
```

A fillable proof is for testing in a PDF viewer. The filler makes a separate marked PDF from a JSON object or array of objects. It preserves registered QR codes, so use a separate test survey for scan tests.

## Feedback cards

Use `survey.to_pdf("card.pdf", page_size="4x6", humanize_schema=settings)` for a local card proof. The four portrait sizes are `4x6`, `5x7`, `half-letter` and `a5`. Letter and A4 use the longer survey layout. Select the size under **Collect → Add Collection Method → Printable form** or set it from the CLI. Use **Collect → View PDF** to inspect an existing registered run. The same page lists forms created by an agent. Upload stacks from **Responses → Upload scans**.

```bash
ep humanize schema create --survey talk.ep --page-size 4x6 --collection-mode self_upload \
  --card-label "A note to the speaker" --card-note "No name needed." -o settings.json
ep surveys export-pdf talk.ep --schema settings.json --title "Post-talk feedback" -o proof.pdf
ep humanize paper create UUID --page-size 4x6 --collection-mode self_upload -o cards.pdf
```

Deploy the settings on the Humanize survey before registering cards. Confirm the note is appropriate for your questions. Matching short linear scales with two to five points share a header. Short single-choice options can appear in a row. Free text defaults to two writing lines. Each card fits on one side. If it overflows, shorten the questions or use sheet mode.

The card footer shows the selected collection instructions and the QR. A mixed survey also directs respondents to the online section. Mock codes on proofs are labeled **PREVIEW ONLY**. Print registered forms at actual size, keeping the four corner marks intact. Scan one cut card per photo or PDF page.

### Style a card and print several per sheet

Save the card style in a Humanize schema. Reuse it with `--base-schema`. A schema can also contain survey-specific settings, so check question names when reusing it for another survey.

```bash
ep humanize assets upload mark.png
ep humanize schema create --survey talk.ep --base-schema settings.json \
  --card-font sans --card-accent '#8E3346' --card-logo-asset <asset-uuid> \
  --collection-instructions "Photograph the whole card with all four corner marks visible." \
  -o seminar.json
ep surveys export-pdf talk.ep --schema seminar.json --title "Post-talk feedback" -o proof.pdf
ep surveys print-sheets proof.pdf --stock letter --copies 4 -o print-test.pdf
ep humanize paper print-sheets cards.pdf --stock a4 -o print-run.pdf
```

The logo is optional. It comes from your asset library, like the survey's logo: a PNG, JPEG, WebP or GIF up to 2 MB and 4,096 pixels per side. Printing it locally needs a Coop login. To print a proof offline, pass the image with `--card-logo mark.png` on `export-pdf`, or `card_logo=` on `to_pdf`. The font can be `serif` or `sans`. Mixed surveys keep the directions for the online portion.

Use the original flat card PDF. Both Letter and A4 fit two 4×6 or 5×7 cards. Half Letter fits twice on Letter and A5 fits twice on A4. Other combinations print one centered card. Print single-sided at 100%, turn off scaling, and check the first sheet with a ruler. Cut along the guides before scanning. One reusable card fills one sheet by default. Use `--copies` for additional reusable cards. Each numbered packet appears exactly once. Request more packets if needed. Keep the original PDF for test filling. Making a print sheet from a proof leaves the codes inactive.
