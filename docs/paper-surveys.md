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

Read any warnings and check the printed instructions. Simple skip, jump and stop conditions use the printed question numbers. Complex rules can require a manual explanation. Unsupported question types get write-in space in the proof.

## Collect paper and web responses together

Use a running Coop server with paper collection enabled. Creating a live form stores a fixed layout for an existing Humanize survey. Use the returned PDF for every photocopy.

```python
coop = Coop()
live = survey.humanize(human_survey_name="Seminar feedback")
uid = live["uuid"]
form = coop.create_paper_form(uid, "handout.pdf", phone_upload=True)
```

Enable phone upload only if participants should submit their own sheets. Otherwise leave it off and scan the stack yourself. The printed identifier tells Coop which template to read. A second photo of the same copy can be counted again.

```python
from uuid import uuid4

upload_id = str(uuid4())  # Keep this value for retries of this same upload.
batch = coop.upload_paper_scan(uid, form["uuid"], "stack.pdf", upload_id=upload_id)
batches = coop.get_paper_batches(uid, form["uuid"])
```

Check **Responses → Paper surveys** to resolve unclear marks and transcribe handwriting. Only accepted pages become responses. Retrieve them with the same call as web responses.

```python
results = coop.get_human_survey_responses(uid)
results.select("agent.collection_interface", "answer.rating", "answer.discussion")
```

Live forms support one anonymous page with fixed options, multiple choice, yes/no, Likert, linear scales, checkboxes and free text. Review warnings before printing. Preserve the four corner marks. Upload a JPEG, PNG, WebP or PDF with one complete sheet per page, up to 50 pages and 32 MB per file. The phone link accepts one image up to 10 MB.
