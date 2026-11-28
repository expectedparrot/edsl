---
name: edsl-human-survey-css
description: Style EDSL humanized surveys with custom CSS and SurveyCSS.
tags: [edsl, reference]
---

# EDSL human survey CSS

Custom CSS for a humanized survey is stored in `humanize_schema['survey']['custom_css']`. EDSL exposes `edsl-*` classes for survey and question elements. Use the documented question-specific classes and verify selectors against the rendered survey.

For a navy prompt on the question named `commute`, use `.edsl-survey-item[data-question-name="commute"] .edsl-question-text { color: #183153; }`. In the rendered preview, inspect that element with `getComputedStyle(element).color` and verify it returns `rgb(24, 49, 83)`.

`SurveyCSS` provides a programmatic interface. For a deployed survey, use the supported `ep humanize css` commands. See the [detailed CSS guide](references/detailed-guide.md) for class names, banner/logo selectors, progress steps, file upload controls, and example rules.
