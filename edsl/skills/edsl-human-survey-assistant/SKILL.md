---
name: edsl-human-survey-assistant
description: Configure an AI chat assistant attached to an EDSL human survey and inspect its interaction data.
tags: [edsl, reference]
---

# Browser chat assistant

```bash
ep humanize schema validate --survey survey.ep --schema settings.json --expect-assistant-page 2 hidden excluded
```

A question setting can affect its whole page. In `data.layout.pages[].assistant`, `chat` controls visibility and `context` controls inclusion in later turns. Repeat assertions with `shown|hidden` and `included|excluded`. Check warnings for unknown question names and `data.layout.assistant.can_fill_answers` for survey-wide filling permission.

[Configuration](references/config.md) · [Conversation and interaction data](references/data.md). For agents acting as respondents use `edsl:edsl-human-survey-agent-access`.
