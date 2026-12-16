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
precedence. A confirmation step before submission requires a separate design.
