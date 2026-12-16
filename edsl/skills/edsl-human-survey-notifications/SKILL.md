---
name: edsl-human-survey-notifications
description: Email survey participants, check access and invitation rosters, set up owner response alerts, transcripts or AI summaries, and inspect delivery status.
tags: [edsl, reference]
---

# Survey email and response notifications

Confirm the recipient and content before configuring email. Ask only about choices the researcher has left open.

- **Automatic owner callbacks** go only to the survey owner's current verified account email, even when `email_allowed` is false. They work on anonymous surveys. If the address is unverified, ask the owner to verify it. Never substitute another address.
- **Participant emails**, including respondent transcripts, and **manual or scheduled sends** require email features. Run `ep humanize email-access` before promising or configuring them. This checks the signed-in account. If the owner's result is false, ask them to email info@expectedparrot.com to request access. If the check fails, explain that access is unconfirmed. Pause restricted sends in either case and handle requested owner callbacks separately.

## Owner response choices

Offer no email, a basic alert, a transcript, an AI summary, or both transcript and summary. Explain billing and get explicit consent before enabling AI. The owner's normal EDSL key settings apply. Provider keys use provider billing. EP-funded jobs require a positive balance on the selected account and deduct credits normally.

Check existing callbacks first to avoid duplicates. If the owner wants a new notification, append one row's options to `ep humanize callbacks create SURVEY_UUID --type human_survey.response_submitted --name "Response"`.

| Content | Options |
| --- | --- |
| Alert | `--owner-email-template owner_response_received` |
| Transcript | `--owner-email-template owner_transcript` |
| Transcript and AI summary | `--owner-email-template owner_transcript --include-summary` |
| AI summary alone | `--owner-summary-only` |

Check client and server support before promising AI summaries. Verify the saved route before reporting success. See [callback setup and verification](references/detailed-guide.md#owner-response-emails) for supported versions, delivery timing, and JSON routes.

## Invitation readiness

```bash
ep humanize check-contacts jobs.ep --delivery-map delivery.json --unique-email --output issues.csv
```

Works on Jobs and AgentLists. Exit 5 still writes the report and returns counts in `error.details[0]`. Use `--summary-only` for one aggregate row. `shared_groups` counts inboxes, `shared_respondents` counts people, and malformed addresses count as `invalid` before duplicate matching. This checks format and mapping only.

Use `ep humanize deliveries` for immediate invitations, `schedules` for recurring or one-time sends, and `callbacks` for survey events. [Filters, templates and delivery status](references/detailed-guide.md)
