---
name: edsl-human-survey-notifications
description: Check invitation rosters and delivery maps, send or schedule human survey notifications, and inspect delivery status.
tags: [edsl, reference]
---

# Invitation readiness and delivery

Emailing respondents, and any manual or scheduled send, is available on approved accounts only. Run `ep humanize email-access` before planning one. Callbacks that only email the survey owner don't need approval, just a verified account email.

```bash
ep humanize check-contacts jobs.ep --delivery-map delivery.json --unique-email --output issues.csv
```

Works on Jobs and AgentLists. Exit 5 still writes the report and returns counts in `error.details[0]`. Use `--summary-only` for one aggregate row. `shared_groups` counts inboxes, `shared_respondents` counts people, and malformed addresses count as `invalid` before duplicate matching. This checks format and mapping only.

Use `ep humanize deliveries` for immediate invitations, `schedules` for recurring or one-time sends, and `callbacks` for survey events. [Filters, templates and delivery status](references/detailed-guide.md)
