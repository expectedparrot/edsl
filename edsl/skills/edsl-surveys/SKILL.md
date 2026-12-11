---
name: edsl-surveys
description: Create and edit EDSL questionnaires, including question types, routing, piping, memory, and survey imports.
tags: [edsl, surveys]
---

# Create or edit a questionnaire

```bash
ep surveys create --question-type linear_scale --question-name rating --question-text "How was the session?" --option-json 1 --option-json 2 --option-json 3 --option-json 4 --option-json 5 --option-label '1=Very poor' --option-label '5=Excellent' --output survey.ep
ep surveys add-question survey.ep --question-type free_text --question-name comments --question-text "What should we improve?"
ep validate --file survey.ep
ep surveys show survey.ep --markdown
```

`--option-json` preserves numeric types. `--option-label` anchors scale points. `show --markdown` renders the questionnaire. Plain `show` returns structured fields and routing.

Rename a question with `ep surveys rename-question survey.ep comments improvements --output revised.ep`.

Edit wording with `ep surveys update-question survey.ep NAME --question-text "..." --output revised.ep`. Repeated `--option` flags supply the complete ordered choice list. For optional answer constraints, inspect `constructor_parameters` in `ep schema show --question-type TYPE`.

- [Construction and editing](references/construction-and-editing.md) covers piping, grouping, per-question models and rehearsals. For a follow-up that explains an answer, `set-memory --target FOLLOWUP=PRIOR` includes the earlier wording and answer.
- [Question path cases](references/question-path-cases.md) verify branching and stop rules.
- [Qualtrics migration](references/qualtrics-migration.md) handles survey URLs and QSFs.
- [Survey API reference](references/survey-reference.md) gives Python constructors and examples.

Web layout and respondent links use `edsl:edsl-human-survey`. Model execution uses `edsl:edsl-run`.
