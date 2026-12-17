# Paper collection quick start

For a printable survey, use the `paper` extra and render a local proof. Set the page size, use saved question names and inspect the warnings and printed skip directions.

```bash
ep humanize schema create --survey survey.ep --paper --page-size letter --collection-mode self_upload -o settings.json
ep surveys export-pdf survey.ep --schema settings.json --title "Session feedback" -o proof.pdf
```

Proof codes are inactive. For live collection, deploy the schema on an active anonymous Humanize survey and register the form with `ep humanize paper create UUID -o registered.pdf`. Check existing print runs before changing a deployed schema. Use a unique packet for each participant in a multi-page or mixed survey.

The companion skill `edsl:edsl-human-survey-paper` covers card templates, exams, test copies, QR uploads, review, online interviews and the EDSL API. Load the relevant reference with the version-matched CLI.

```bash
ep skills show edsl-human-survey-paper --reference SKILL.md
ep skills show edsl-human-survey-paper --reference references/questions.md
ep skills show edsl-human-survey-paper --reference references/design.md
ep skills show edsl-human-survey-paper --reference references/collection.md
ep skills show edsl-human-survey-paper --reference references/python.md
```
