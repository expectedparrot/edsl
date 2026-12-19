---
name: edsl-human-survey-javascript
description: Add browser-side JavaScript hooks to EDSL humanized survey questions and retrieve logged events.
tags: [edsl, reference]
---

# Question scripts and browser events

Record an event inside a question hook with `ep.log(eventName, payload)`. Download all events with `ep humanize events UUID --all --output events.jsonl`. Join responses by `response_uuid` and distinguish questions by name.

Test scripts locally before deploying with `ep humanize serve-local survey.ep --javascript choice:question.ready=choice.js`. It runs hooks, `ep.log` and shared state in Expected Parrot's respondent renderer and writes events in the downloaded format.

To remove a hook from a draft, use `ep humanize schema create --survey survey.ep --base-schema pilot.json --clear-javascript choice --output public.json`. Repeat the flag for each question.

[Script fields, hooks and sandbox](references/detailed-guide.md) · [Event records](references/events.md)
