# Answer alerts and webhooks

Confirm the destination and event before creating a callback. Live responses can trigger it immediately. Treat the URL and signing secret as credentials. Keep both out of study files and reports.

## Choose one event for each alert

| Event | When it fires |
| --- | --- |
| `human_survey.answer_matched` | First recorded match per response, even if abandoned (conversational surveys: only once completed) |
| `human_survey.response_submitted` | Each submission, optionally filtered on the final answer |
| `human_survey_respondent.response_submitted` | Each submission by a respondent on the agent list |
| `human_survey_respondent.completed` | First completion by a respondent on the agent list |

The first two include anonymous responses. Answer conditions apply only to those two events and can notify the owner or a webhook. Registering both for the same condition can generate two alerts. Later edits never retract the first match. Delivery can take about a minute.

```bash
ep humanize callbacks create SURVEY_UUID --name "Urgent response" --question priority --equals urgent --callback-url "$CALLBACK_URL"
```

For a final-answer check, add `--type human_survey.response_submitted`. String matching is exact and case-sensitive. Use `--contains urgent` for a checkbox selection. Use `--equals 5 --json-value` for the number 5 or `--equals false --json-value` for a boolean. The same flag works with `--contains`.

The command above posts to the webhook only. Add `--owner-email-template owner_answer_matched` to email the owner too, after checking `ep humanize email-access`. Repeat `--callback-url` for up to three public HTTPS endpoints per callback. A survey can have up to 20 callbacks. See [Python callback examples](detailed-guide.md).

## Receive and test the event

- Check the signature on the raw body using a Standard Webhooks library and the `webhook-id`, `webhook-timestamp` and `webhook-signature` headers. Get each destination's signing secret from the survey's callbacks in the web app.
- Read `event_type`, `text` (the callback name), `survey_uuid`, `callback_uuid` and, when present, `response_uuid`. A condition adds `question_name`, `operator` and `matched_value`. For a list, this is the matching member.
- For first matches, `matched_on` records a page save (`page_save`), recorded answer edit (`answer_edit`), background completion (`background_question_completion`), offline sync (`offline_sync`), accepted paper response (`paper_scan`) or completed conversational survey (`conversation_completion`). Offline alerts wait for sync. Conversation alerts wait for completion.
- Deduplicate on `event_id`, also sent as `Idempotency-Key`. Acknowledge with a 2xx response. Each destination retries connection failures, 408, 429 and 5xx up to three times. Redirects fail.
- Previews send no alerts. Use an authorized test deployment and a synthetic response through its participant link. Check a match, a non-match and a change before submission. Verify the expected event count and exclude test responses from analysis.
