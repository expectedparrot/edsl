---
name: edsl-offline-surveys
description: Export an offline survey as standalone HTML for fieldwork, back up interviews in JSON session archives, and import completed responses into local EDSL Results.
tags: [edsl, surveys, offline, html, fieldwork, results]
---

# Collect interviews with an offline survey

## Publish a hosted offline survey

For an iPhone fieldworker link, use the existing Humanize deployment or create one with `ep humanize create --survey survey.ep --name "Field interviews"`. Pass its UUID to `ep humanize field-link HUMAN_SURVEY_UUID`. Check status and share `data.fieldworker_url` with the interviewers. An incompatible survey returns a validation error explaining which features need changes. Fieldworkers open the URL while connected, wait for **Ready for offline use**, collect interviews in the same browser, then choose **Sync completed interviews** when connected. Read the ordinary Humanize Responses tab at `data.responses_url` or save the results with `ep humanize responses HUMAN_SURVEY_UUID --output responses.ep`. Repeating field-link for the same questionnaire returns the same URL. A changed questionnaire gets its own version and URL. Earlier links still sync to the same deployment.

## Export the survey

```bash
ep surveys export-offline household.ep -o survey.html --title "Household survey"
```

The first standalone export downloads the pinned renderer from EP. Later exports can reuse the verified local cache offline. Distribute the **same HTML file** to all fieldworkers. Retain a copy with the archives to identify the exact survey version. A linked package supplies the survey ID. For an unlinked survey, pass `--survey-id household-2026` to keep the same project ID across exports. The exporter checks questions, piping, routing and randomization. If it reports an unsupported feature, inspect the validation error before changing the survey.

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

## Optional dashboard sync

Create the file with `ep surveys export-offline household.ep -o survey.html --sync` to register the snapshot and embed a revocable, upload-only grant using the researcher’s account. Give this file only to authorized fieldworkers. Once connected, a fieldworker chooses **Sync completed interviews** directly. An acknowledged duplicate counts as synced. Conflicting IDs need review. Retrying an interrupted upload uses the original session IDs. If the endpoint is unavailable or the file was exported without `--sync`, use the JSON archive and local import commands above. All interviews remain in the archive after a sync.
