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

## Collect paper and web responses together

Use a running Coop server with paper collection enabled. Creating a live form stores a fixed layout for an existing Humanize survey. Use the registered PDF when collecting responses.

```python
coop = Coop()
live = survey.humanize(human_survey_name="Seminar feedback")
uid = live["uuid"]
form = coop.create_paper_form(uid, "handout.pdf", phone_upload=True)
```

Enable phone upload only if participants should submit their own sheets. Otherwise leave it off and scan the stack yourself. The printed identifier tells Coop which template to read. A second photo of a reusable single page can be counted again.

```python
from uuid import uuid4

upload_id = str(uuid4())  # Keep this value for retries of this same upload.
batch = coop.upload_paper_scan(uid, form["uuid"], "stack.pdf", upload_id=upload_id)
batches = coop.get_paper_batches(uid, form["uuid"])
```

Check **Responses → Paper surveys** to resolve unclear marks and transcribe handwriting. Each accepted sheet or complete packet becomes one response. Retrieve them with the same call as web responses.

```python
results = coop.get_human_survey_responses(uid)
results.select("agent.collection_interface", "answer.rating", "answer.discussion")
```

Live forms support anonymous surveys with fixed options, multiple choice, yes/no, Likert, linear scales, checkboxes and free text. Review warnings before printing. Preserve the four corner marks. Upload a JPEG, PNG, WebP or PDF with one complete sheet per page, up to 50 pages and 32 MB per file. The phone link accepts one image up to 10 MB.

## Multi-page packets and handwriting

```python
run = coop.create_paper_form(
    uid, "class.pdf", packets=20, phone_upload=True, transcribe_handwriting=True
)
print(run["packets"], run["page_count"])  # Number of sets, sheets per set
```

Print the PDF once. Give one numbered set to each participant. Sheets can arrive out of order and in separate uploads. The scanner checks each page identifier, rejects repeats and waits for every sheet before applying skip rules. Each question must fit on one sheet. Request up to 100 sets, with at most 50 sheets per set and 500 total.

With the default `packets=0`, a single-page form is reusable and a longer form gets one unique set. Generate a new run for additional sets. Keep sheets from different runs in separate upload batches.

Handwriting transcription is off by default. Enabling it requires a configured server and sends detected write-in areas to OpenAI. The organizer must check the proposed wording against the scan before acceptance. If the service fails, the organizer can enter text manually.

## Continue with an online interview

Put the paper questions first. Coopr prints up to the first browser-only question, such as an interview, and keeps the remaining questions in their original order online. For example, to ask about a handwritten answer named `discussion`, add a `QuestionInterview` whose guide includes `The participant wrote {{ discussion.answer }}. Ask about one specific detail.` If the question is skipped, account for the missing answer in the guide.

The respondent scans the private QR, sends a photo of every sheet or hands the paper to staff, and selects **Continue online**. Save the link before returning the paper. The browser waits for any handwriting or ambiguous marks to be reviewed. A blank trailing section can be answered online. A stop rule can finish the survey entirely on paper. For independent sections the creator can enable `allow_online_first` to let staff scan later. Both sections must be received to produce a completed Result.

Use `survey.paper.modes` to require a printable question or move a printable question online. Registration defaults, CLI examples and answer files are covered in the [paper workflow](../edsl/skills/edsl-human-survey/references/paper-surveys.md).

```bash
ep surveys export-pdf survey.ep --fillable -o proof.pdf
ep surveys fill-pdf proof.pdf --answers answers.json -o marked.pdf
ep humanize paper create UUID --packets 30 --phone-upload -o forms.pdf
```

A fillable proof is for testing in a PDF viewer. The filler makes a separate marked PDF from a JSON object or array of objects. It preserves registered QR codes, so use a separate test survey for scan tests.

## Feedback cards

Use `survey.to_pdf("card.pdf", page_size="4x6", humanize_schema=settings)` for a local card proof. The four portrait sizes are `4x6`, `5x7`, `half-letter` and `a5`. Letter and A4 use the longer survey layout. Select the size in Humanize under **Responses → Paper surveys** or set it from the CLI.

```bash
ep humanize schema create --survey talk.ep --paper --page-size 4x6 --phone-upload \
  --card-label "A note to the speaker" --card-note "No name needed." -o settings.json
ep surveys export-pdf talk.ep --schema settings.json --title "Post-talk feedback" -o proof.pdf
ep humanize paper create UUID --page-size 4x6 --phone-upload -o cards.pdf
```

Deploy the settings on the Humanize survey before registering cards. Confirm the note is appropriate for your questions. Matching short linear scales with two to five points share a header. Short single-choice options can appear in a row. Free text defaults to two writing lines. Each card fits on one side. If it overflows, shorten the questions or use sheet mode.

Every phone-enabled page says **Scan to submit**. The card footer includes photo instructions and the QR. A staff-only card asks for its return. A mixed survey without phone uploads directs respondents to the online section. Mock codes on proofs are labeled **PREVIEW ONLY**. Print registered forms at actual size, keeping the four corner marks intact. Scan one cut card per photo or PDF page.
