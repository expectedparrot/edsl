# Reviewing what the reader left open

`ep jobs read-scans` settles every clear mark, digitizes drawings and, with a transcription model, reads handwriting. A field stays `None` with `Needs review: ...` in its comment only when a person must decide. `data.needs_people` counts them and `data.review` names the copy, sheets, fields and reasons. Read the same scan files again in the same order after settling them; copy IDs follow that order. Results packages are immutable, so write the re-read to a new path, or add `--revise` to save a new revision of the same `.ep` and keep its Expected Parrot link for `ep push`.

## A person reviews in Humanize (preferred)

`--review-survey review-survey.ep` saves a Job with one question per open field, in that field's own type (choices, a number, a drawing canvas or text), each showing the crop. It uploads crops of answers when deployed, so confirm with the user first.

```bash
ep humanize create --jobs review-survey.ep --scenario_method single_scenario --name "Review paper scans"
ep humanize responses <human_survey_uuid> --output review-answers.ep
ep jobs read-scans quiz.ep scans.pdf --form quiz.pdf --readings review-answers.ep -o results.ep
```

A reviewer's answers are listed in `agent.paper_reviewed`. "Can't tell" leaves the field open.

## Corrections file

For a handful of fields, the user may state the values directly. With `--review-dir crops`, each review entry's `crops` maps a field to an image of that area. Do not fill in values the user has not given you.

```json
{"copy-0003": {"why": "Because the river froze", "year": 1789, "colors": ["red", "white"]}}
```

```bash
ep jobs read-scans quiz.ep scans.pdf --form quiz.pdf --corrections corrections.json -o results.ep
```

Keys are the printed field names. A multi-part question uses one key per part, such as `win.1` and `win.2` for a range or `m.1` for the first matrix row. Values use the printed option labels, a list for several marks, a number on a scale and text for handwriting. Corrections override every other reading.

## Running the transcription Job separately

`--review-job review-job.ep` saves the vision-model Job instead of running it, for checking cost, comparing models or running in the background:

```bash
ep jobs cost review-job.ep
ep run review-job.ep --model gpt-4o --output readings.ep
ep jobs read-scans quiz.ep scans.pdf --form quiz.pdf --readings readings.ep -o results.ep
```

It has one free-text question, `reading`, and one scenario per field with the crop and field-specific instructions (`ep jobs preview-prompt review-job.ep reading`). Replies are parsed into the field's format; `UNCLEAR` or a reply that does not fit stays open.

## What each flag means

| Reason | Value to supply |
| --- | --- |
| Transcribe the handwriting. | The text or number written in the box |
| Check the proofreading marks... | The complete revised passage |
| More than one circle filled. / Several circles are lightly marked. | The intended option, or nothing |
| More than one mark on the scale. / The mark is off the scale. | The intended scale value |
| Only one bracket leg reaches the line. / A bracket leg is off the scale. | The two endpoints, keyed `name.1` and `name.2` |
| ... replied ...: ... | The value the model could not give |
