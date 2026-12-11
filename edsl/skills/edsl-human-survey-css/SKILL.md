---
name: edsl-human-survey-css
description: Style EDSL humanized surveys with custom CSS and SurveyCSS.
tags: [edsl, reference]
---

# Style a human survey

```bash
ep humanize schema create --survey survey.ep --inline-options recommend -o web.json
ep humanize schema create --survey survey.ep --base-schema approved.json --append-css designer.css -o pilot.json
```

`--inline-options` targets one saved question name and wraps choices on narrow screens. Repeat `--append-css` in cascade order. `--custom-css` replaces the stylesheet at `humanize_schema['survey']['custom_css']`.

Scope a prompt rule with `.edsl-survey-item[data-question-name="commute"] .edsl-question-text`. Use `ep humanize css` on deployed surveys. [SurveyCSS, selectors and examples](references/detailed-guide.md)
