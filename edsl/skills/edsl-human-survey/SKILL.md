---
name: edsl-human-survey
description: Configure web surveys for human respondents, including pages, Back navigation, access settings, styling and response collection.
tags: [edsl, reference]
---

# Create a respondent link

Before deployment, confirm which response emails the researcher wants, if any, and who should receive them. When email comes up, follow `ep skills show edsl-human-survey-notifications --reference SKILL.md` before promising delivery. Participant invitations do not imply owner alerts. A transcript request alone does not authorize an AI summary.

```bash
ep auth status
ep check
ep humanize schema create --survey survey.ep --optional comments --output web.json
ep humanize create --survey survey.ep --schema web.json --name "Feedback"
ep humanize schema get UUID
```

Use saved question names. Omit the schema for default settings. Verify deployed settings with the returned UUID. The creation receipt supplies separate respondent, preview and management URLs. Invitations require a delivery. Preview a local draft with `ep humanize preview --survey survey.ep --schema web.json`. Revise existing settings with `schema create --base-schema current.json`.

For page assignments, run `ep humanize schema validate --survey survey.ep --schema web.json --expect-page consent --expect-page flavor,texture --expect-page comments`. Inspect `data.layout.pages` on mismatch. Use `--expect-page-count` for totals. Assistant visibility and later context are page-wide.

Pipe earlier answers into browser wording or interview guides with `{{ rating.answer }}`. Check conditional copy with `ep surveys check-wording survey.ep --schema web.json --cases approved.json --output wording-check.csv`. Each case supplies a name, answers and expected wording. For multilingual interviews validate the rendered guide and test the route for each language.

For in-person interviews or places without a reliable connection, give interviewers a fieldworker link instead of the respondent link. Read `edsl:edsl-offline-surveys` before deploying, since many survey features and any changed Humanize setting can't run offline.

[Schema](references/humanize-schema.md) · [Grouped pages and messages](references/grouped-pages-and-messages.md) · [Background questions](references/background-questions.md) · [Interview questions](references/question-interview.md) · [Interview languages](references/interview-languages.md) · [Partial responses](references/in-progress-responses.md) · [Live edits](references/editing-live-surveys.md)
