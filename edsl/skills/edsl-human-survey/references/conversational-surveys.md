# Conversational surveys

A conversation link has an AI interviewer ask a published survey's questions. People reply in their own words, by typing, dictating or on a live call, and their replies become ordinary answers. For one open-ended interview inside a regular web survey, use a [`QuestionInterview`](question-interview.md) instead.

## Before creating a link

Conversations use the owner's credits, and anyone with the link can start one. Confirm the limit and whether to offer live calls with the researcher. Don't create a link just to test a survey: the owner can preview the written interview under **Collect** > **Add Collection Method** > **Conversational survey**.

The survey needs:

- only multiple choice, yes/no, checkbox, numerical, linear scale, five-point Likert, free text and interview questions
- a fixed order, with no randomization, sampled options, shared state, thinking questions, messages or instructions
- no sign-in requirement, scenarios, agent list or Prolific study
- interviews with a plain text guide: no voice-only mode, intro screen, JavaScript or custom text interview settings

Skip rules and piping work. JavaScript on other questions is ignored without an error, so move any validation it does into the question itself, such as `min_value` and `max_value`. Give consent wording outside the link, since messages aren't supported.

## Create and share

```bash
ep humanize create --survey survey.ep --name "Food and cooking"
ep humanize conversation create UUID --name "Pilot" --limit 500
```

Share `data.url`. The `respondent_url` from `ep humanize create` is the regular web form. The limit covers the link's total spending, and defaults to 1,000 credits.

Add `--live-calls` to also offer hands-free calls, in English and up to five minutes. Keep those surveys short, and set a low `max_turns` on interview questions: on a call, only that limit ends the interview.

`--interviewer-model` and `--extractor-model` take `claude-opus-5-5` (the default) or `claude-sonnet-4-6`.

## Manage

```bash
ep humanize conversation list UUID
ep humanize conversation update UUID --limit 1000 --no-live-calls
ep humanize conversation pause UUID
ep humanize conversation resume UUID
```

Add `--link LINK_UUID` when there are several links. Check `spent` against `limit`: a link at its limit stops taking replies. After editing the survey, create a new link and pause the old one.

In Python, use `Coop().create_conversation_link(uuid, name=..., live_calls=..., limit=...)`, `list_conversation_links(uuid)` and `update_conversation_link(uuid, link_uuid, active=False)`.

## Results

`ep humanize responses UUID --output responses.ep` includes completed conversations. Tell them apart by `agent.assigned_mode` (`conversation` or `conversation_voice`) and `agent.collector_name`, the link's name. Report the mode alongside the answers when a study mixes conversations with the web form.
