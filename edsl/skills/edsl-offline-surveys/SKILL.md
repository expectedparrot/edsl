---
name: edsl-offline-surveys
description: Export an offline survey as standalone HTML for fieldwork, back up interviews in JSON session archives, and import completed responses into local EDSL Results.
tags: [edsl, surveys, offline, html, fieldwork, results]
---

# Collect interviews with an offline survey

## Check the survey runs offline

Quotas, balanced assignment and live results that depend on shared state require an online survey. Neither offline format can coordinate responses across devices.

Both the fieldworker link and the standalone export refuse a survey that can't run entirely offline. Check before deploying a survey meant for offline interviews.

Supported questions: free text, edit, survey message, email, URL, list, numerical, numerical range, date, date/time, yes/no, multiple choice and checkbox (with or without "other"), dropdown, Likert, linear scale, rank, top-k, matrix, checkbox matrix, budget, demand, distribution and dictionary. Other types, such as side by side, drawing, file upload and interview questions, need an online respondent link. Options and matrix rows must be fixed text or numbers. A matrix with `item_labels`, `column_labels` or `cell_labels` needs an online respondent link. Wording can pipe in one earlier answer such as `{{ age.answer }}`. Each skip or stop rule must be a single comparison or membership test against an earlier answer, such as `{{ age.answer }} < 18` or `{{ region.answer }} in ['North', 'East']`. Option shuffles and question shuffles within a block work, but not together with branching. Pinned options, question sampling, grouped pages, agent lists, scenario lists and survey memory don't. For a fieldworker link, any Humanize setting changed from its default also blocks the link, and the survey must be active.

If the survey depends on an unsupported feature, tell the user and let them choose between changing it and collecting online instead.

## Publish a hosted offline survey

For an iPhone fieldworker link, use the existing Humanize deployment or create one with `ep humanize create --survey survey.ep --name "Field interviews"`. Pass its UUID to `ep humanize field-link HUMAN_SURVEY_UUID`. Check status and share `data.fieldworker_url` with the interviewers.

An incompatible survey returns a `VALIDATION_ERROR` that lists every problem, survey-wide settings (`"question": None`) and per question. Pass them on to the user grouped the same way and propose a change for each. Don't change the deployed survey to make the link work without asking. The dashboard's **Participants > Offline access** tab shows the same list.

Fieldworkers open the URL on the phone while connected, in the browser they'll use for fieldwork, bookmark it and wait for **Ready for offline use**. Interviews then work in airplane mode. To continue after closing the tab, they reopen the same link in the same browser and choose **Resume**. Back online, they choose **Sync completed interviews** and check the synced count. Interviews the server didn't accept are listed on the page and stay on the phone. Read the ordinary Humanize Responses tab at `data.responses_url` or save the results with `ep humanize responses HUMAN_SURVEY_UUID --output responses.ep`. Repeating field-link for the same questionnaire returns the same URL. A changed questionnaire gets its own version and URL. Earlier links still sync to the same deployment. Anyone with a fieldworker link can submit interviews, so share it only with interviewers. Pausing the survey doesn't stop offline interviews. To stop a link, or if it reaches someone it shouldn't, the user chooses **Replace link** under **Participants > Offline access**. There is no CLI command for this. The old link stops working and synced responses are kept. Interviewers need the new link, opened in the same browser as before, to sync interviews still on their phones.

Each link accepts up to 5,000 interviews of up to 1 MB each. Interviews over a limit stay on the phone and are listed after a sync.

Unsynced interviews exist only in the phone's browser. Clearing browser data deletes them, and the browser can delete them on its own when the phone runs low on space, or in Safari on iPhone after about 7 days without opening the link. Tell interviewers to sync within a few days. The page warns when the browser may clear them.

Synced interviews are ordinary Humanize responses with these agent fields:

| Field | Meaning |
|---|---|
| `agent.collection_interface` | `fieldwork` for an offline interview, `browser` online |
| `agent.fieldworker_id` | The ID the interviewer entered |
| `agent.fieldwork_survey_version` | The link version of the questions that was asked |
| `agent.fieldwork_started_at`, `agent.fieldwork_completed_at` | When the interview ran on the phone (UTC) |

Sync time isn't interview time, so use the fieldwork timestamps for timing. Separate offline and online responses with `agent.collection_interface` when the mode could affect answers. If the survey changed during fieldwork, check `agent.fieldwork_survey_version` before pooling answers to a changed question.

## Export the survey

```bash
ep surveys export-offline household.ep -o survey.html --title "Household survey"
```

The first standalone export downloads the pinned renderer from EP. Later exports can reuse the verified local cache offline. Distribute the **same HTML file** to all fieldworkers. A standalone file does not sync to EP. Use a fieldworker link when interviews need to sync. Retain a copy with the archives to identify the exact survey version. A linked package supplies the survey ID. For an unlinked survey, pass `--survey-id household-2026` to keep the same project ID across exports. The exporter checks questions, piping, routing and randomization. If it reports an unsupported feature, inspect the validation error before changing the survey.

## Collect and back up interviews

Open the HTML directly in Chrome, enter a fieldworker ID, and start an interview. Each new interview gets its own session ID. Browser Back returns to the dashboard with the current draft. **Resume** continues from that position.

Chrome saves the collection and current form draft to local storage as they change. After a crash, reopen the same file at the same path in the same browser profile and select **Resume**. If the dashboard reports browser recovery is unavailable or full, back up the open collection to JSON. Use **Export session archive**, then **Import session archive** with the downloaded file to verify the backup. To continue later, open the same HTML and import that JSON. Archives include completed, in-progress and abandoned sessions. Browser recovery and exported files contain plaintext respondent data. On a shared device, verify the JSON backup before selecting **Clear local collection**. The CSV export is an analysis table of completed interviews.

## Import completed interviews locally

Put the HTML and one or more fieldworker JSON archives in the same directory. In that directory, run the preview, inspect the counts, then import to a local Results package.

For incoming fieldworker backups, `ep inspect backup.json` identifies one file. Use `ep surveys offline-inventory first.json second.json` to compare the recorded statuses and identify matching questionnaire versions across files before requesting the matching HTML. Group counts describe backup records and can include repeated sessions. The group's dry-run template shows how to validate and deduplicate once the field page is available.

```bash
ep surveys import-offline survey.html fw01.json fw02.json -o responses.ep --dry-run
ep surveys import-offline survey.html fw01.json fw02.json -o responses.ep
ep results select --file responses.ep --column 'answer.*' --column agent.fieldworker_id
```

Check the CLI envelope's `status` and `warnings`. The receipt counts new, imported, duplicate and unfinished sessions. Subsequent imports into the same package append new completed interviews and skip identical session IDs. A version mismatch, invalid archive or conflicting completed session aborts the batch. Inspect `error.details` for the affected archives or IDs and retain the originals for review.

To recover the Survey definition alone, run `ep surveys import-offline survey.html -o restored-survey.ep`. To inspect the archive JSON Schema for this release, run `ep surveys offline-archive-schema`.
