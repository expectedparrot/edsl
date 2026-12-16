# Give respondents a copy of their answers

Use this for a browser survey that ends on the standard Coopr completion
page. The respondent can print the submitted answers or save them as a PDF.
Confirm that this is appropriate for the study, especially on shared devices.

```sh
ep humanize schema create --survey survey.ep --show-response-summary --output humanize.json
```

Keep existing settings with `--base-schema`. To turn the feature off on a
copy of a configuration, use `--no-response-summary`. The JSON setting is
`{"survey": {"show_response_summary": true}}`.

Use text, numerical, radio, checkbox and matrix questions. The summary uses
the wording served to the respondent. Generated answers, skipped questions,
attachments and browser metadata are excluded. The answers are available
in the completing tab while that page stays open. A refresh cannot recover
the summary. The browser print dialog provides the PDF option.

Rehearse a short route and a long route, including any screen-out. Verify
each page shows only the submitted answers on that path. A discarded
attempt, an external redirect or a separate completion message takes
precedence. To restrict receipts to one exit, leave the global flag off
and set `survey.response_summary_on_exit` to a list of standalone text
compute names. Each must return the literal `end` and stop the survey.

## Let people review before submitting

Place a standalone `SurveyMessage` called `review` immediately before the
stop. Give both the same skip condition. Include this in the base schema.

```json
{"survey": {"response_reviews": {"review": true}}}
```

Use `false` for a read-only review. Use `true` only for independent text,
number and single-choice questions. Edit a response, check the preview,
then submit. Test that assigned blocks stay fixed and skipped prompts remain
hidden. Answer-dependent routing, piped responses, timers and answer-triggered
state writes prevent edits. A refresh reloads the original submitted answers.
