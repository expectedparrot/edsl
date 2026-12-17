---
name: edsl-human-survey
description: Configure web surveys for human respondents, including pages, Back navigation, access settings, styling and response collection.
tags: [edsl, reference]
---

# Create a respondent link

Use `ep humanize voice web-link HUMAN_SURVEY_UUID` for a hands-free browser interview. Use `ep humanize voice call HUMAN_SURVEY_UUID` to preview a direct phone or WhatsApp call. These invitations use a dedicated `--outbound` agent and skip extension entry. Add `--confirm` only when authorized to contact the recipient. For a hosted phone extension, use `ep humanize voice enable HUMAN_SURVEY_UUID` on a configured Coopr deployment. Use `status` and `disable` to manage it. Anyone with the extension can participate. Unclear answers can use owner credits. For a self-hosted questionnaire over the phone, WhatsApp Business or the web, use `ep humanize voice rehearse` and `ep humanize voice serve`. ElevenLabs Agents handles speech by default. EDSL marks one answer at a time and re-asks only for clarification. Use `elevenlabs-config` to preview the agent locally, `elevenlabs-create` to create it remotely and `results` to export answers. Use `ep humanize schema create --survey survey.ep --voice -o web.json` for separate browser form controls. See [voice surveys](references/voice-surveys.md).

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

[Schema](references/humanize-schema.md) · [Grouped pages and messages](references/grouped-pages-and-messages.md) · [Background questions](references/background-questions.md) · [Interview questions](references/question-interview.md) · [Interview languages](references/interview-languages.md) · [Partial responses](references/in-progress-responses.md) · [Live edits](references/editing-live-surveys.md)
