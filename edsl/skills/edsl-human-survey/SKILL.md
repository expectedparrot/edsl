---
name: edsl-human-survey
description: Configure web surveys for human respondents, including pages, Back navigation, access settings, styling and response collection.
tags: [edsl, reference]
---

# Create a respondent link

Use `ep humanize voice web-link HUMAN_SURVEY_UUID` for a hands-free browser interview. Use `ep humanize voice call HUMAN_SURVEY_UUID` to preview a direct phone or WhatsApp call. These invitations use a dedicated `--outbound` agent and skip extension entry. Add `--confirm` only when authorized to contact the recipient. For a hosted phone extension, use `ep humanize voice enable HUMAN_SURVEY_UUID` on a configured Coopr deployment. Use `status` and `disable` to manage it. Anyone with the extension can participate. Unclear answers can use owner credits. For a self-hosted questionnaire over the phone, WhatsApp Business or the web, use `ep humanize voice rehearse` and `ep humanize voice serve`. ElevenLabs Agents handles speech by default. EDSL marks one answer at a time and re-asks only for clarification. Use `elevenlabs-config` to preview the agent locally, `elevenlabs-create` to create it remotely and `results` to export answers. Use `ep humanize schema create --survey survey.ep --voice -o web.json` for separate browser form controls. See [voice surveys](references/voice-surveys.md).

If the researcher wants to email respondents, or to be emailed about responses, follow `ep skills show edsl-human-survey-notifications --reference SKILL.md`.

```bash
ep auth status
ep check
ep humanize schema create --survey survey.ep --optional comments --output web.json
ep humanize create --survey survey.ep --schema web.json --name "Feedback"
ep humanize schema get UUID
```

Publish from an `.ep` file, not from a survey that exists only in a script, so the user can edit it online with `ep edit survey.ep`. Use saved question names. Omit the schema for default settings. Verify deployed settings with the returned UUID. The creation receipt supplies separate respondent, preview and management URLs. Preview a local draft with `ep humanize preview --survey survey.ep --schema web.json`. Revise existing settings with `schema create --base-schema current.json`.

Invitations require a delivery. Check `ep humanize email-access` before relying on email. For invitations, answer alerts and webhooks, see `edsl:edsl-human-survey-notifications`.

For page assignments, run `ep humanize schema validate --survey survey.ep --schema web.json --expect-page consent --expect-page flavor,texture --expect-page comments`. Inspect `data.layout.pages` on mismatch. Use `--expect-page-count` for totals. Assistant visibility and later context are page-wide.

Pipe earlier answers into browser wording or interview guides with `{{ rating.answer }}`. Check conditional copy with `ep surveys check-wording survey.ep --schema web.json --cases approved.json --output wording-check.csv`. Each case supplies a name, answers and expected wording. For multilingual interviews validate the rendered guide and test the route for each language.

Before deploying an interview, confirm text, voice or both if the researcher has left the mode open. Recommend setting `multilingual` explicitly unless the study needs a specific language. For AI-text detection, skip blank input to prevent a stalled response. See [background questions](references/background-questions.md).

For shuffling, sampling and random branches, see `ep skills show edsl-surveys --reference references/randomization.md`. Check draws through the deployed preview.

For in-person interviews or places without a reliable connection, give interviewers a fieldworker link instead of the respondent link. Read `edsl:edsl-offline-surveys` before deploying, since many survey features and any changed Humanize setting can't run offline.

To share quotas, balanced assignments, live results or other state across respondents, read the human surveys page of `edsl:edsl-shared-state` (`ep skills show edsl-shared-state --reference references/human-surveys.md`). It lists what can't be combined with shared state and how to retrieve the state afterwards.

[Schema](references/humanize-schema.md) · [Grouped pages and messages](references/grouped-pages-and-messages.md) · [Interview questions](references/question-interview.md) · [Interview languages](references/interview-languages.md) · [Partial responses](references/in-progress-responses.md) · [Live edits](references/editing-live-surveys.md)

Use `edsl:edsl-human-survey-paper` for print layouts, registered forms, scan review and a QR handoff to an online interview. The [paper quick start](references/paper-surveys.md) covers the first proof and registration.
