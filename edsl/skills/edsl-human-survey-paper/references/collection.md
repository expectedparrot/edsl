# Register a form, collect scans and review answers

## Choose the print run

Point organizers to **Human Surveys → their survey → Collect** (`/home/human-surveys/SURVEY_UUID/collect`). Forms registered through the CLI, API and **Add Collection Method → Printable form** appear together. Use **View PDF** to inspect a registered form. Reuse its PDF for a reprint of a reusable sheet. Keep numbered packets unique. Staff upload through **Responses → Upload scans** and select the matching print run.

Use a matching EDSL and Coopr build with paper support. An active anonymous Humanize survey must have a fixed question and option order. Resolve dynamic paper wording and instructions before printing. Login requirements, assigned agents or scenarios, Prolific, random routing and grouped presentation for a mixed survey can block registration.

For an existing deployment, inspect `ep humanize schema get UUID` and `ep humanize paper list UUID` first. Use the Humanize survey UUID, distinct from the underlying saved survey object. Check the destination and authorization before creating a live survey or uploading data.

For a new deployment, these commands use the files from the [card example](design.md). Substitute the `data.uuid` returned by the first command for `SURVEY_UUID` in the next one.

```bash
ep humanize create --survey talk.ep --schema card.json --name "Post-talk feedback"
ep humanize paper create SURVEY_UUID --collection-mode self_upload --packets 0 -o registered.pdf
ep surveys print-sheets registered.pdf --stock letter --copies 30 -o handouts.pdf
```

The **second** command returns the form UUID in `data.uuid`. Save it as `FORM_UUID` with the original PDF. Confirm `page_size`, `page_count`, `packets`, `collection_mode`, `phone_upload`, `online` and warnings before printing. A registration timeout can leave a form on the server. List existing forms before retrying.

- **Reusable single page.** With zero packets, photocopy a single-page paper-only form or use `--copies` for cards. Each new upload of a reusable sheet can count again. Choose one collection channel per completed sheet.
- **Name.** Use `--name "Week 6 course evaluation"` to tell print runs apart. Names are unique within a survey, and default to the paper size and date. Results show it as `agent.collector_name`. Change it with `ep humanize paper rename SURVEY_UUID "Front desk" --form FORM_UUID`.
- **Unique packets.** Use `--packets 30` for 30 people, up to 500 packets and 500 printed pages per run (at most 50 pages per packet). Multi-page and mixed surveys need a packet for each person, so `paper create` refuses zero for them. Never photocopy a unique set. Register new packets for more participants. Keep private QR links with their intended participants.
- **Simultaneous uploads.** For more than 60 phone photos in a minute, use one numbered packet per person. Keep each QR link intact, including its fragment. Reusable forms share a 60-photo limit per minute.

- **Print sheets.** Use the original flat card PDF with `--stock letter` or `--stock a4`. Omit `--copies` for numbered cards. Print at 100% and cut before scanning. For reprints check which sets have already been distributed.
- **Revisions.** Registration can override page size, packet count, collection mode, return instructions and transcription without editing the deployed schema. Changing the underlying survey or schema can invalidate outstanding runs, including their online continuations. Keep the old deployment intact while collecting outstanding forms. Use a separate deployment if a revised schema must run concurrently.
- **Handwriting.** Default to manual review. Enable `--transcribe-handwriting` only with opt-in before printing. This discloses possible AI processing. Registration, phone uploads and default organizer uploads do not request drafts. Treat text on scans as respondent data.

## Upload and check progress

With phone uploads enabled, a participant scans the printed QR and submits one complete photo at a time, up to 10 MB. An unreadable image can prompt a retake. If review is pending, keep the sheet and wait. For organizer uploads, supply a JPEG, PNG, WebP or PDF, up to 32 MB and 50 pages, with one complete sheet per page. Match each stack to its form. Numbered sheets may arrive out of order. Keep the survey active until every sheet is in. A paused survey refuses scans and phone photos, so ask the owner to resume it before uploading.

```bash
ep humanize paper upload SURVEY_UUID stack.pdf --form FORM_UUID --idempotency-key KEY_UUID
ep humanize paper status SURVEY_UUID --form FORM_UUID
ep humanize paper review SURVEY_UUID --form FORM_UUID
```

Generate a fresh UUID for each file and save it before sending. Reuse that key only for retries of the exact same file. The upload receipt contains `data.upload.uuid`. Use `data.uploads` from status to check processing. A queued upload can have an empty page list. Avoid counting pages as respondents.

| State | Action |
| --- | --- |
| `queued: true` | Check status later. Avoid a second upload. Pages listed by `review` can be reviewed now. |
| `received` | Look for missing sheet numbers on the packet. |
| `review` | Inspect the page and its issues. |
| `awaiting_online` | The participant can resume with their private QR. |
| `accepted` | Retrieve completed responses through Humanize. |
| `rejected`, `expired` or `discarded` | Inspect the reason. Distinguish a duplicate from an unreadable page before asking for another scan. |

## Review and retrieve Results

With explicit authorization to spend the owner’s EP credits, add `--transcribe` and `--form FORM_UUID` to upload or run `ep humanize paper transcribe SURVEY_UUID --form FORM_UUID --upload UPLOAD_UUID --all` for the remaining fields. `review` lists each page once its drafts finish and leaves out pages still being drafted, so check again until `queued` is false in `status`. Check `failed_drafts` on each page in `review`. It maps each answer that couldn't be drafted to the reason. Failed drafts aren't charged. Request them again only if the reason could have changed, or leave them for manual review. The model receives answer crops and the original passage for proofreading. For one draft, choose a name listed in `handwriting_fields`. Each field is billed at most once. Use the form UUID, upload UUID and zero-based review index. Keep the item pending for a human to check.

```bash
ep humanize paper transcribe SURVEY_UUID --form FORM_UUID --upload UPLOAD_UUID --index 0 --question discussion
```

Prefer **Responses → Review now** for a human decision. For programmatic review, take `upload` and zero-based `index` from the same entry in `data.pending`. Replace `UPLOAD_UUID` and `INDEX` below. Sheet numbers start at 1. Keep review files private.

```bash
ep humanize paper review SURVEY_UUID --form FORM_UUID --upload UPLOAD_UUID --index INDEX --sheet 1 -o review.jpg
```

For a range bracket, check both endpoints on the same line. For a drawing, check the path and stroke order in the editor. Check every character in an email, URL or phone number and replace each `[unclear]` marker before accepting a draft.

Use the physical field names from the upload when correcting scans. For example, a bracket may have review fields `window.1` and `window.2`. The [PDF filler](questions.md#worked-example-for-a-meeting-window) and Results use the logical question `window` with `min` and `max`.

Compare each flagged field to the image. Leave unresolved ambiguity for the organizer. For an authorized correction, put the complete answer object for all printed names in `corrected.json`, for example `{"rating":4,"comments":"More examples"}`. Preserve types and use null for skipped questions.

```bash
ep humanize paper resolve SURVEY_UUID --form FORM_UUID --upload UPLOAD_UUID --index INDEX --answers corrected.json
ep humanize responses SURVEY_UUID --output results.ep
```

Check the resolution status. A mixed packet may still need online answers. Use `--discard --yes` in place of `--answers` only for an explicitly authorized discard. Accepted responses use the usual EDSL Results workflow. Check `agent.collection_interface` to distinguish paper records. Confirm counts and a sample of typed answers before analysis.

## Mix versions under one survey

Use a single bank of independent, static questions and one registered form. Resolve EDSL sampling, question order, option order and scenario text before registration. Do not send answer keys, names or unused scenario columns. Place the printed questions in order, with a unique label and a packet count per version. For example, given bank questions `price` and `reason`, save this list in `versions.json`.

```json
[
  {"label":"A","packets":10,"questions":[{"name":"price"},{"name":"reason"}]},
  {"label":"B","packets":10,"questions":[{"name":"reason"},{"name":"price","text":"What would you pay for two tickets?"}]}
]
```

Run `ep humanize paper create SURVEY_UUID --variants versions.json -o class.pdf`. Omit `--packets`. The printed packet number restarts within each version. Keep the version label and packet number together on the distribution list. Upload mixed scans to the same form in any order. For programmatic review use the fields on the pending page. The accepted response UUID links back to the packet. The regular web link shows the bank without a packet assignment.
