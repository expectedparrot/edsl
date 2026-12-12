---
name: edsl-human-survey-assistant
description: Configure an AI chat assistant attached to an EDSL human survey and inspect its interaction data.
tags: [edsl, reference]
---

# EDSL human survey assistant

EDSL can attach an AI chat assistant to a humanized survey, configure which questions it can assist with, and retrieve assistant interaction data. Use the humanize assistant CLI commands and schema fields documented by the installed version; see [configuration](references/config.md) and [data](references/data.md).

To check a protocol that hides chat on the second screen and excludes it from later turns, append `--expect-assistant-page 2 hidden excluded` to the validation command. Repeat for other screens using `shown|hidden` and `included|excluded`. Inspect exit code 5 for a mismatch.

Before fielding, run `ep humanize schema validate --survey survey.ep --schema settings.json`. For an enabled helper, `data.layout.pages[].assistant.chat` says whether chat is available on each configured screen. Independently, `context` says whether the screen can be included on later turns. A setting on one question can affect the whole group. Check warnings for a misspelled or retired question name, and `data.layout.assistant.can_fill_answers` for the survey-wide filling permission.

The assistant is separate from agent participation access (`edsl:edsl-human-survey-agent-access`).
