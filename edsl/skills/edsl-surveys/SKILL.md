---
name: edsl-surveys
description: Take a survey as a coding agent, resume interviews and save Results. Audit drafts and create or edit EDSL surveys, including question types, routing, randomization, option sampling, piping, memory, and survey imports.
tags: [edsl, surveys]
---

# Create, edit or take a questionnaire

## Take a survey as a coding agent

When asked to answer from study materials, start a private draft. The CLI records your answers locally without calling a model. Use `--respondent coding-agent` for your own answers and `--respondent human` only for answers a person supplied.

```sh
ep surveys take survey.ep --draft work.json --respondent coding-agent
```

1. Read `data.next.question_text`, `instructions` and any `respondent_instructions`. Check the relevant materials before answering. You can stop to research and run the same command to resume.
2. Follow `response_instructions`, `answer_schema` and any `constraints`. Write a JSON object keyed by question name to `reply.json`, for example `{"sample_size":48}`. Use option codes only when requested.
3. Run `ep surveys take survey.ep --draft work.json --answers reply.json`. Check `data.validated` and read the new `data.next`. To revise an answer in the current interview, submit the same name again or remove it with `--clear NAME`.
4. If a value fails validation, read `error.details[0].errors` and `error.details[0].expected`. Correct and resubmit the whole update. A rejected update leaves the draft unchanged.
5. When `data.next` is null, run `ep surveys take survey.ep --draft work.json -o response.ep`. Verify the row with `ep results select response.ep --column 'answer.*'`.

If all answers are ready, inspect `ep surveys response-schema survey.ep` and use `ep surveys take survey.ep --answers answers.json --respondent coding-agent -o response.ep`. A survey alone produces one row of Results.

### Taking a sequence of interviews

Omit `--interview-index` to take every interview in assignment order. Use either list or both. Lists supplied with a Survey are crossed. A saved Jobs package uses its own schedule, including any specific agent and scenario pairings.

```sh
ep surveys take survey.ep --scenarios places.ep --agents people.ep --draft work.json --respondent coding-agent
ep surveys take survey.ep --scenarios places.ep --agents people.ep --draft work.json --answers reply.json
ep surveys take survey.ep --scenarios places.ep --agents people.ep --draft work.json -o all.ep
```

Repeat the second command with fresh answers until `data.next` is null. A reply updates only the current interview. Completing its last reachable question moves to the next interview automatically. Check `data.updated_interview_index` for the row just saved and `data.interview_index` for the current row. Indices start at zero. The next question can have the same name with different wording or choices. Read its context again.

Use the same input files and draft to resume. Check `data.completed_interviews` against `data.planned_interviews` on multi-interview drafts. Finalize once with `-o` for one Results package in assignment order. `--partial` can export the completed interviews and a started interview with missing answers. It leaves out untouched interviews and preserves the draft for later. Answers needed for routing are still required.

```sh
ep jobs take paired.ep --draft pairs.json --respondent coding-agent
ep jobs take paired.ep --draft pairs.json --answers reply.json
ep jobs take paired.ep --draft pairs.json -o responses.ep
ep results select responses.ep --column 'answer.*'
```

For direct export without a draft, pass `--answers replies.json -o responses.ep`. For multiple interviews supply an array of objects in assignment order, such as `[{"travel":"Tram"},{"travel":"Bus"}]`. One interview takes a single object.

To take just one interview use `ep jobs take paired.ep --interview-index 1 --draft one.json`. Repeat the same index with a separate draft when resuming or exporting that interview. Older single-interview drafts from a multi-interview schedule need their original index (zero if omitted).

Each Results row preserves the assigned agent and scenario. No provider is called. Fixed wording and options may contain scenario and agent placeholders. Randomized order or options, prior-answer templates and model execution are outside this command.

## Create or edit a questionnaire

For pretesting, cognitive interviews, burden estimates and scale reliability see `edsl:edsl-survey-pretesting`.

For a measurement audit of a text or Markdown draft, run `ep surveys review-draft DRAFT`. Read its review guide alongside the questionnaire and the researcher's brief. Keep sound items verbatim. To make a revised copy, save a JSON list of `{"original": "exact passage", "replacement": "revised passage"}` edits and run `ep surveys review-draft DRAFT --edits edits.json -o revised.md`. Include item IDs in excerpts when wording repeats.

For an audit of a saved survey, use `ep surveys audit survey.ep` to read the instrument and the offline reviewer brief. Identify the likely effect on answers and check whether each proposed edit preserves the original measure. Preview all findings, then apply the selected edits in one command. For routine revisions across multiple questions, use `ep surveys update-questions survey.ep --patches patches.json`. See [Questionnaire review and bulk edits](references/questionnaire-review.md) for the file format and examples.

```bash
ep surveys create --question-type linear_scale --question-name rating --question-text "How was the session?" --option-json 1 --option-json 2 --option-json 3 --option-json 4 --option-json 5 --option-label '1=Very poor' --option-label '5=Excellent' --output survey.ep
ep surveys add-question survey.ep --question-type free_text --question-name comments --question-text "What should we improve?"
ep validate --file survey.ep
ep surveys show survey.ep --markdown
```

`--option-json` preserves numeric types. `--option-label` anchors scale points. `show --markdown` renders the questionnaire. Plain `show` returns structured fields and routing.

Rename a question with `ep surveys rename-question survey.ep comments improvements --output revised.ep`.

Edit wording with `ep surveys update-question survey.ep NAME --question-text "..." --output revised.ep`. Repeated `--option` flags supply the complete ordered choice list. For optional answer constraints, inspect `constructor_parameters` in `ep schema show --question-type TYPE`.

To draw a random subset per interview, keep the multiple-choice option list or template and run `ep surveys update-question draft.ep NAME --patch '{"option_sample_size":2}' -o revised.ep`. Sampling occurs after resolving the list. For a full shuffle use `ep surveys set-option-randomization`. Check saved interviews with `ep results exposure results.ep --question NAME --options`. Compare the displayed list and one-based answer position with the recorded prompt.

- [Construction and editing](references/construction-and-editing.md) covers piping, grouping, per-question models and rehearsals. For a follow-up that explains an answer, `set-memory --target FOLLOWUP=PRIOR` includes the earlier wording and answer.
- [Randomization and exposure](references/randomization.md) maps each design to Results fields and analysis denominators.
- [Question path cases](references/question-path-cases.md) verify branching and stop rules.
- [Qualtrics migration](references/qualtrics-migration.md) handles survey URLs and QSFs.
- [Background questions and API contracts](references/full-reference.md) cover thinking questions, image generation and AI-text detection.
- [Survey API reference](references/survey-reference.md) gives Python constructors and examples.

Standalone HTML surveys and fieldworker archives use `edsl:edsl-offline-surveys`. Web layout and respondent links use `edsl:edsl-human-survey`. Model execution uses `edsl:edsl-run`.

For specific Qualtrics-style designs (nested randomizers, eligible-block draws, quotas, scores, tables, timers and drawings), see the [imported survey and randomization recipes](references/qsf-design-recipes.md).

To choose a printable response format by research goal, run `ep skills show edsl-human-survey-paper --reference references/questions.md`. For a printable exam or questionnaire, run `ep surveys export-pdf survey.ep --fillable -o proof.pdf`. Simulate a respondent with `ep surveys fill-pdf proof.pdf --answers answers.json -o marked.pdf`, using a JSON object keyed by printed question names. Use `edsl:edsl-human-survey-paper` for card layouts, registered forms, online interviews and scan review.
