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

Set `survey.paper.collection_mode` in the Humanize schema or pass `--collection-mode` to `ep humanize schema create`, `ep surveys export-pdf` or `ep humanize paper create`. Both `Survey.to_pdf` and `Coop.create_paper_form` accept the same keyword. One QR serves the scanner and, where applicable, the participant's phone.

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

Use `survey.paper.collection_instructions` for up to 100 characters of custom return text. Check the fit and wording on a proof. This overrides the body on cards and sheets, while preserving the heading and any required continuation directions. The legacy `phone_upload` alone selects `self_upload` when true and `proctor` when false. Conflicting settings are rejected. Prefer just the mode for new forms.

## Collect paper and web responses together

Use a running Coop server with paper collection enabled. Creating a live form stores a fixed layout for an existing Humanize survey. Use the registered PDF when collecting responses.

```python
coop = Coop()
live = survey.humanize(human_survey_name="Seminar feedback")
uid = live["uuid"]
form = coop.create_paper_form(uid, "handout.pdf", collection_mode="self_upload")
```

Enable phone upload only if participants should submit their own sheets. Otherwise leave it off and scan the stack yourself. The printed identifier tells Coop which template to read. A second photo of a reusable single page can be counted again.

```python
from uuid import uuid4

upload_id = str(uuid4())  # Keep this value for retries of this same upload.
batch = coop.upload_paper_scan(uid, form["uuid"], "stack.pdf", upload_id=upload_id)
batches = coop.get_paper_batches(uid, form["uuid"])
```

Open **Responses → Review now** to resolve unclear marks and transcribe handwriting. Each accepted sheet or complete packet becomes one response. Retrieve them with the same call as web responses.

```python
results = coop.get_human_survey_responses(uid)
results.select("agent.collection_interface", "answer.rating", "answer.discussion")
```

Live forms support anonymous surveys with fixed options, multiple choice, yes/no, Likert, linear scales, checkboxes and free text. Review warnings before printing. Preserve the four corner marks. Upload a JPEG, PNG, WebP or PDF with one complete sheet per page, up to 50 pages and 32 MB per file. The phone link accepts one image up to 10 MB.

## Multi-page packets and handwriting

```python
run = coop.create_paper_form(
    uid, "class.pdf", packets=20, collection_mode="self_upload", transcribe_handwriting=True
)
print(run["packets"], run["page_count"])  # Number of sets, sheets per set
```

Print the PDF once. Give one numbered set to each participant. Sheets can arrive out of order and in separate uploads. The scanner checks each page identifier, rejects repeats and waits for every sheet before applying skip rules. Each question must fit on one sheet. Request up to 100 sets, with at most 50 sheets per set and 500 total.

With the default `packets=0`, a single-page form is reusable and a longer form gets one unique set. Generate a new run for additional sets. Keep sheets from different runs in separate upload batches.

Handwriting drafts are optional. Enable `transcribe_handwriting` before printing to tell respondents that an AI may transcribe handwritten answers. Registration and uploads never request drafts. In **Responses → Review now**, check the marked area and select **Request AI draft** for one answer. The survey owner pays EP credits for that draft. Manual review is always available.

For an authenticated agent, choose a pending review and a question from its `handwriting_fields`. Use the batch UUID and zero-based index from that review.

```bash
ep humanize paper transcribe SURVEY_UUID --form FORM_UUID --batch BATCH_UUID --index 0 --question discussion
```

```python
receipt = coop.request_paper_draft(uid, form_uuid, batch_uuid, 0, question_name="discussion")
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
ep humanize schema create --survey talk.ep --paper --page-size 4x6 --collection-mode self_upload \
  --card-label "A note to the speaker" --card-note "No name needed." -o settings.json
ep surveys export-pdf talk.ep --schema settings.json --title "Post-talk feedback" -o proof.pdf
ep humanize paper create UUID --page-size 4x6 --collection-mode self_upload -o cards.pdf
```

Deploy the settings on the Humanize survey before registering cards. Confirm the note is appropriate for your questions. Matching short linear scales with two to five points share a header. Short single-choice options can appear in a row. Free text defaults to two writing lines. Each card fits on one side. If it overflows, shorten the questions or use sheet mode.

The card footer shows the selected collection instructions and the QR. A mixed survey also directs respondents to the online section. Mock codes on proofs are labeled **PREVIEW ONLY**. Print registered forms at actual size, keeping the four corner marks intact. Scan one cut card per photo or PDF page.

### Style a card and print several per sheet

Save the card style in a Humanize schema. Reuse it with `--base-schema`. A schema can also contain survey-specific settings, so check question names when reusing it for another survey.

```bash
ep humanize schema create --survey talk.ep --base-schema settings.json \
  --card-font sans --card-accent '#8E3346' --card-logo mark.png \
  --card-instructions "Photograph the whole card with all four corner marks visible." \
  -o seminar.json
ep surveys export-pdf talk.ep --schema seminar.json --title "Post-talk feedback" -o proof.pdf
ep surveys print-sheets proof.pdf --stock letter --copies 4 -o print-test.pdf
ep humanize paper print-sheets cards.pdf --stock a4 -o print-run.pdf
```

The logo is optional. Use a PNG up to 96 KiB, 1,600 pixels per side and 1.2 megapixels. The schema embeds the image. The font can be `serif` or `sans`. Custom instructions apply only to paper-only cards. Mixed surveys keep the directions for the online portion.

Use the original flat card PDF. Both Letter and A4 fit two 4×6 or 5×7 cards. Half Letter fits twice on Letter and A5 fits twice on A4. Other combinations print one centered card. Print single-sided at 100%, turn off scaling, and check the first sheet with a ruler. Cut along the guides before scanning. One reusable card fills one sheet by default. Use `--copies` for additional reusable cards. Each numbered packet appears exactly once. Request more packets if needed. Keep the original PDF for test filling. Making a print sheet from a proof leaves the codes inactive.
