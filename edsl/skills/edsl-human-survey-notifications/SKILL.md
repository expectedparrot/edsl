---
name: edsl-human-survey-notifications
description: Email human survey respondents, send the survey owner response alerts, transcripts or AI summaries, configure answer alerts and webhooks, check invitation rosters and delivery maps, and schedule sends or inspect delivery status.
tags: [edsl, reference]
---

# Survey emails

Emailing respondents, and any manual or scheduled send, is available on approved accounts only. Run `ep humanize email-access` before planning one. Callbacks that only email the survey owner don't need approval, just a verified account email.

## Emails to the survey owner

The owner can get a basic alert, a transcript, an AI summary, or a transcript with a summary each time a response is submitted. If they haven't said which, ask.

AI summaries use the owner's credits for every response. Before turning them on, say so and get a clear yes. Asking for an alert or a transcript isn't asking for a summary.

1. Run `ep humanize callbacks list SURVEY_UUID` first, so the owner doesn't get the same email twice or pay for two summaries.
2. Add one row's options to `ep humanize callbacks create SURVEY_UUID --name "New response" --type human_survey.response_submitted`.
3. Run `ep humanize callbacks get SURVEY_UUID CALLBACK_UUID`. Check that the callback is active and, if you asked for a summary, that the owner route's `config.summary.enabled` is `true`. If it isn't, don't say summaries are on.

| Email | Options |
| --- | --- |
| Alert | `--owner-email-template owner_response_received` |
| Transcript | `--owner-email-template owner_transcript` |
| Transcript and AI summary | `--owner-email-template owner_transcript --summary` |
| AI summary only | `--owner-email-template owner_response_summary --summary` |

## Invitations

```bash
ep humanize check-contacts jobs.ep --delivery-map delivery.json --unique-email --output issues.csv
```

Works on Jobs and AgentLists. Exit 5 still writes the report and returns counts in `error.details[0]`. Use `--summary-only` for one aggregate row. `shared_groups` counts inboxes, `shared_respondents` counts people, and malformed addresses count as `invalid` before duplicate matching. This checks format and mapping only.

Use `ep humanize deliveries` for immediate invitations, `schedules` for recurring or one-time sends, and `callbacks` for survey events. Webhook-only callbacks need no email approval. See [answer alerts and webhooks](references/webhooks.md) for event timing, typed comparisons, delivery retries and testing.

[Filters, templates and delivery status](references/detailed-guide.md)
