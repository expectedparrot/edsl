---
name: edsl-human-survey-javascript
description: Add browser-side JavaScript hooks to EDSL humanized survey questions and retrieve logged events.
tags: [edsl, reference]
---

# EDSL human survey JavaScript

EDSL humanized survey questions can include browser-side scripts for interactive behavior and event logging. Use the documented question script fields and hooks; scripts can record events with `ep.log(eventName, payload)`. Download them after fieldwork with `ep humanize events <uuid> --all --output events.jsonl`. Each event carries its question name and `response_uuid` for joining to responses. Check the [detailed JavaScript guide](references/detailed-guide.md) and [event reference](references/events.md), then use installed `ep humanize` help for configuration and retrieval commands.

To remove scripts from selected questions in a local draft, run `ep humanize schema create --survey survey.ep --base-schema pilot.json --clear-javascript choice --output public.json`. Repeat `--clear-javascript` for each question. The command validates the revised settings before saving them.

This bundle documents EDSL's integration surface. Browser code must follow the documented sandbox and event contracts.
