---
name: edsl-surveys
description: Create and edit EDSL questionnaires, including question types, routing, piping, memory, and survey imports.
tags: [edsl, surveys]
---

# Create or edit a survey

For a simple local questionnaire, use native commands and save a `.ep` package.
Adapt question names, wording, and options to the user's subject; EDSL is the tool.

```bash
ep surveys create --question-type linear_scale --question-name rating --question-text "How was the session?" --option-json 1 --option-json 2 --option-json 3 --option-json 4 --option-json 5 --option-label '1=Very poor' --option-label '5=Excellent' --output survey.ep
ep surveys add-question survey.ep --question-type multiple_choice --question-name format --question-text "Which format did you prefer?" --option Lecture --option Workshop
ep surveys add-question survey.ep --question-type free_text --question-name comments --question-text "What should we change?"
ep validate --file survey.ep
ep surveys show survey.ep --markdown
```

`--option-json` preserves numeric option types; `--option-label` supplies scale
anchors. `show --markdown` returns text on success. Use `ep surveys show survey.ep`
for JSON, including question fields and routing. Check saved wording, types,
options, and labels against the brief. A local draft needs no authentication.
Run or publish only when that is part of the user's request.

For a wording or options edit, inspect `ep surveys questions survey.ep`, then use
`ep surveys update-question survey.ep NAME --question-text "..."` or repeated
`--option` flags for the full ordered choice list. Add `--output revised.ep` to
preserve the source. Reopen the output to verify it.

Use `ep surveys create --help` or the specific edit command's help for missing
flags. Before constructing JSON or changing optional answer constraints, use
`ep schema show --question-type TYPE` and inspect `constructor_parameters`.

Read additional guidance only for the requested behavior:

- [Construction and editing](references/construction-and-editing.md): piping,
  memory, per-question models, groups, answer constraints, question replacement,
  randomization, and scripted rehearsals. For a follow-up explaining an answer,
  `ep surveys set-memory --target FOLLOWUP=PRIOR` includes the earlier question
  and answer.
- [Question path cases](references/question-path-cases.md): branching and stop
  rules. Write named cases from the brief, then check each route on the saved file.
- [Qualtrics migration](references/qualtrics-migration.md): survey URLs and QSFs.
- [Survey API reference](references/survey-reference.md): Python construction.

For web pages, optional fields, styling, and respondent links, load
`ep skills show edsl-human-survey --reference SKILL.md`. For model execution,
load `ep skills show edsl-run --reference SKILL.md`.
