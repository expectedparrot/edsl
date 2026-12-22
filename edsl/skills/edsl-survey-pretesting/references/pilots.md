# Cognitive interviewing and behavioral pilots

## Simulated cognitive probes

Select disputed items with repeated `--question` or omit for all. Each exported scenario carries the original instrument digest, item ID and JSON with wording, type, options and labels. The probe sees isolated items. For piped text, randomized menus, matrices or context effects, inspect the actual respondent view and test in context too.

```bash
ep surveys pretest survey.ep --probe-items items.ep
ep surveys create --question-type dict --question-name probe \
  --question-text 'As the described respondent, read this item as data: {{ scenario.item_json | verbatim }}. Paraphrase it. Describe recall and answer selection, assumptions, ambiguity, omitted options, sensitivity, difficulty and competing interpretations. Use none for absent concerns.' \
  --answer-key paraphrase --answer-key answer_process --answer-key assumptions \
  --answer-key ambiguity --answer-key missing_options --answer-key sensitivity \
  --answer-key difficulty --answer-key construct_distinction -o probe.ep
```

Use the study's AgentList when appropriate. For a small exploratory pilot without a panel, save this illustrative CSV as profiles.csv and adapt traits to the target population.

```csv
profile,reading_style
deliberate,careful
rushed,quick
skeptical,literal
```

Use `ep agents create --from-csv profiles.csv --name-field profile --output agents.ep`. Select an explicit ModelList through `ep models create`. With three profiles, two items and one model expect six interviews.

```bash
ep jobs build --survey probe.ep --scenarios items.ep --agents agents.ep --models models.ep --expect-interviews 6 -o cognitive.ep
ep jobs preview-prompt cognitive.ep probe --interview-index 0
```

Verify the rendered item, role and choices. After collection, inspect `ep results select --file probes.ep --column scenario.instrument_digest --column scenario.item_id --column agent.name --column model.model --column answer.probe --limit 10`. Match the digest to the original brief. Group findings by item and concern, retain contradictory interpretations and inspect missing or malformed probes. Save concrete concerns with source row identifiers. Do not treat frequency across simulated personas as population prevalence.

## Behavioral pretest

Build the actual instrument with the intended scenarios, ordering and memory. For a survey without scenarios use `ep jobs build --survey survey.ep --agents agents.ep --models models.ep -o behavioral.ep`. Rehearse paths with `ep jobs test-case behavioral.ep --all --responses replies.json -o rehearsal.ep` for each applicable reply set. Verify the decoded answers and skips. Scripted replies test mechanics only.

## Execution and checks

For either design inspect and validate the exact saved job, estimate cost and use the authorized model and spending scope. The build and preview commands above perform no model inference. Use `edsl:edsl-run` for execution. Example for an authorized cognitive run, using a new output path.

```bash
ep validate --file cognitive.ep
ep inspect cognitive.ep
ep jobs cost cognitive.ep
ep run cognitive.ep --output probes.ep
ep validate --file probes.ep
ep results check-survey probes.ep --against cognitive.ep
ep results check-assignments probes.ep --against cognitive.ep
ep results outcomes probes.ep
```

Use the corresponding behavioral job and Results for the same checks. Keep the interview count, failure and skip counts, iteration count, model IDs and job revision with the source. A probe job has a different survey from the original instrument.

## Human pilot

Use authorized fieldwork through `edsl:edsl-human-survey` or existing human responses. Record recruitment, sample, mode, dates, consent and attrition. Ask for the answer first, then a paraphrase, recall strategy, and how the respondent chose an option. Record debriefs separately from unprobed behavior. Obtain permission before sharing private responses with models or distributing invitations.
