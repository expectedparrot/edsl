# Survey and Coop API

Use the CLI for ordinary agent work. The following Python examples are for applications using EDSL directly. They use the files and names from the [card example](design.md).

## Local PDF API

```python
import json
from pathlib import Path
from edsl import Survey
from edsl.surveys.paper_fill import fill_pdf
from edsl.surveys.paper_print import print_sheets

survey = Survey.load("talk.ep")
settings = json.loads(Path("card.json").read_text())
proof = survey.to_pdf("proof.pdf", title="Post-talk feedback", humanize_schema=settings)
fill_pdf("proof.pdf", {"rating": 5, "comments": "Clear examples"}, "sample.pdf")
pdf_bytes, counts = print_sheets(Path("proof.pdf").read_bytes(), stock="letter", copies=4)
Path("four-cards.pdf").write_bytes(pdf_bytes)
```

`Survey.to_pdf` returns a PDF FileStore. The filename is optional. Use `page_size="a4"` to override the schema or `fillable=True` for a local interactive proof. Use the original flat card PDF for print sheets. These functions do not register a collection.

## Live collection API

The following calls use the authenticated `Coop` client. Follow the [registration and privacy guidance](collection.md). Start with the existing Humanize survey UUID when available. Only run `humanize` for a new deployment.

```python
from edsl import Coop

coop = Coop()
live = survey.humanize(human_survey_name="Post-talk feedback", humanize_schema=settings)
uid = live["uuid"]
form = coop.create_paper_form(uid, "registered.pdf", collection_mode="self_upload", packets=0)
fid = form["uuid"]
```

`create_paper_form` returns the registered PDF as `form["pdf"]`, a FileStore, plus the UUID and layout summary. Use `collection_mode="either"` to offer both routes or `"proctor"` to turn off participant photo uploads. Both `survey.to_pdf` and `coop.create_paper_form` accept `collection_mode` and `collection_instructions`. Other registration options include `name`, `packets`, `page_size` and `transcribe_handwriting`. Give each print run a `name` that's unique within the survey, such as `"Week 6 course evaluation"`. It appears on **Collect** and as `agent.collector_name` in the results, and defaults to the paper size and date. Change it with `coop.rename_paper_form(uid, fid, "Front desk")`. Preserve the form UUID and file. Each call registers a new form.

```python
from uuid import uuid4

idempotency_key = str(uuid4())  # Save this key before sending and reuse it on retry.
upload = coop.upload_paper_scan(uid, fid, "stack.pdf", idempotency_key=idempotency_key)
uploads = coop.get_paper_uploads(uid, fid)
```

Check the upload with the matching `upload["uuid"]` again after processing. Use `coop.list_paper_forms(uid)` to recover form identifiers. For an entry with `status == "review"`, use its original zero-based position in the upload's `pages` list and the containing upload UUID.

| Call | Return |
| --- | --- |
| `coop.get_paper_preview(uid, fid, upload_uuid, index, sheet=1)` | JPEG bytes of the selected review sheet |
| `coop.resolve_paper_review(uid, fid, upload_uuid, index, answers=verified)` | Resolution status for a complete, checked answer dictionary |
| `coop.request_paper_upload_drafts(uid, form, upload)` | Queue remaining paid drafts for human review. Use `transcribe=True` on `upload_paper_scan` to request them at upload. Both require prior disclosure and explicit owner authorization. |
| `coop.request_paper_draft(uid, form, upload, index, question_name="discussion")` | Explicitly request one AI draft using the owner's EP credits. Check it against the scan before resolving. |
| `coop.get_human_survey_responses(uid)` | Completed responses, including accepted paper results |

Once the survey has completed responses, inspect the same columns used for web collection.

```python
results = coop.get_human_survey_responses(uid)
results.select("agent.collection_interface", "answer.rating", "answer.comments")
```

For a mixed print run, pass the [version list](collection.md#mix-versions-under-one-survey) as `variants` to `coop.create_paper_form(uid, "class.pdf", variants=versions)`. One PDF contains the versions in list order. For local testing pass `fill_pdf` a list of answer dictionaries in the same packet order. Questions omitted by a version are unpresented in Results. Inspect `scenario.paper_version`, `scenario.paper_packet`, `scenario.paper_parameters` and `scenario.paper_question_order` alongside the answers.
