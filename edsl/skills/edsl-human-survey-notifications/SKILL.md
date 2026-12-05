---
name: edsl-human-survey-notifications
description: Check invitation rosters and delivery maps, send or schedule human survey notifications, and inspect delivery status.
tags: [edsl, reference]
---

# EDSL human survey notifications

EDSL exposes notification functionality for deployed human surveys, including immediate deliveries, scheduled deliveries, event callbacks, respondent filters, templates, and delivery status. Use `ep humanize deliveries`, `schedules`, and `callbacks` commands or the corresponding EDSL notification APIs. Run `ep humanize --help` to discover installed options.

Before handing off invitations, run `ep humanize check-contacts jobs.ep --delivery-map delivery.json --output contact-issues.csv`. This local check reads every respondent’s mapped trait. Add `--unique-email` when each respondent needs a separate inbox. A failed readiness check exits 5 and still writes the report. Read the counts in `error.details[0]`. The same command works on a saved AgentList.

For a handoff that calls for totals, add `--summary-only`. With `--output readiness.csv`, it writes one aggregate row even when the roster fails. Use `shared_groups` for inboxes and `shared_respondents` for people. Malformed text counts under `invalid` before duplicate matching. This offline format check does not establish mailbox ownership or reachability.

See the [detailed notification guide](references/detailed-guide.md) for configuration and status fields. This skill describes EDSL integration mechanics; recruitment design and messaging strategy are EP Agent research workflows.
