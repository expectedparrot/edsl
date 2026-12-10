---
name: edsl-human-survey
description: Configure web surveys for human respondents, including pages, Back navigation, access settings, styling and response collection.
tags: [edsl, reference]
---

# EDSL humanized surveys

For a basic respondent link from a saved survey, use this short path after
checking cloud access with `ep auth status` and `ep check`:

```bash
ep humanize schema create --survey survey.ep --optional comments --output humanize.json
ep humanize create --survey survey.ep --schema humanize.json --name "Feedback"
ep humanize status UUID
```

Use the actual question name in `--optional`, and omit schema customization if
none was requested. Schema creation validates the local configuration. Read the
returned UUID and respondent, preview, and management URLs from the JSON receipt.
Use `ep humanize schema get UUID` to verify deployed settings. For a preview of a
local draft, use `ep humanize preview --survey survey.ep --schema humanize.json`;
it takes a local file, not a deployed survey UUID. A deployed survey's preview
link is available from its receipt. Creating a survey does not send invitations.

`Survey.humanize()` configures an EDSL survey for browser-based respondents. EDSL's `ep humanize` commands create and manage deployed surveys, previews, schemas, responses, respondents, schedules, deliveries, and callbacks, and pause or resume response collection. Discover exact flags with `ep humanize --help` and the relevant subcommand help.

Before fielding, run `ep humanize schema validate --survey survey.ep --schema humanize.json`. Compare `data.layout.pages` with the page boundaries the researcher requested and inspect `data.layout.pages[].assistant` for page-wide chat and later context, and `data.layout.assistant` for survey-wide answer filling. If the brief specifies the questions on each screen, assert them with `--expect-page consent --expect-page flavor,texture --expect-page comments`. For a total alone, use `--expect-page-count 3`. A mismatch returns the observed layout and exits with code 5. Use `runway check survey.ep --schema humanize.json --json` for local preview coverage.

To revise a local web configuration, use `ep humanize schema create --survey survey.ep --base-schema current.json --output revised.json` with the desired controls. Use `ep surveys questions survey.ep` to match the question wording to its saved name.

Memory modes for simulated `.run()` jobs do not apply to humanized surveys. Pipe earlier answers into later question text with `{{ question_name.answer }}`. For API details, consult [schema](references/humanize-schema.md), [grouped pages](references/grouped-pages-and-messages.md), [background questions](references/background-questions.md), [interviews](references/question-interview.md), [in-progress responses](references/in-progress-responses.md), [live editing](references/editing-live-surveys.md), and [interview languages](references/interview-languages.md).

For an AI follow-up, create a question of type `interview`. Put `{{ rating.answer }}` directly in its interview guide when the interviewer needs the earlier rating. For wording that changes with a language selection, use a Jinja `{% if %}` in the structured question text so responses stay in one column. With `ep humanize schema validate --survey survey.ep --schema browser.json --answers '{"rating":2}'`, supply each example language and inspect `rendered_question_texts`, the rendered guide, and the language assigned to each active mode. When the participant chooses the language for the opening turn, route to an interview configured for that language and check both paths with `ep surveys check-paths`.

For one local wording check, use `ep surveys check-wording survey.ep --answers '{"channel":"Phone"}' --expect next "When should we call?"`. Repeat `--expect` for additional questions in that answer history. Supply `--schema` if checking specific browser settings.

For copy sign-off across answer histories, run `ep surveys check-wording survey.ep --schema web.json --cases approved.json --output wording-check.csv`. The examples file has a `cases` list. Each entry has a unique `name`, sample `answers`, and an `expected` object mapping question names to exact approved wording. A mismatch writes the comparison report and exits with code 5. Use the same command after editing the survey.

Related EDSL bundles: `edsl:edsl-human-survey-agent-access`, `edsl:edsl-human-survey-assistant`, `edsl:edsl-human-survey-css`, `edsl:edsl-human-survey-javascript`, `edsl:edsl-human-survey-notifications`, `edsl:edsl-human-survey-preview`, and `edsl:edsl-prolific`.
