# Review a questionnaire and accept edits

Run `ep surveys audit original.ep` for a reviewer brief, the full instrument and its source digest. This step works offline. A JSON file written by `-o` contains the report directly. On stdout the report is under `data`. Read the instrument in order, including instructions, response options and routing. Record substantive problems and their likely effect on the answers. Keep sound questions as written.

Save one finding per question in a JSON object like this. Copy the brief's `source_digest` into the object to bind your proposals to that revision.

```json
{
  "findings": [{
    "question": "hours",
    "problem": "The word ‘excellent’ in ‘our excellent proposal’ endorses the proposal.",
    "effect": "Respondents may feel encouraged to report support.",
    "patch": {"question_text": "Do you support or oppose the proposal for evening hours?"},
    "measurement_change": "Removes the endorsement. The proposal, eligible respondents and support scale stay the same."
  }]
}
```

Use `patch: {}` for a problem that needs researcher input, a new question, or a routing change. An empty findings list is valid. Supported review patches change wording or supply the complete ordered response options. Inspect the before and after values and the reviewer's assessment. Mechanical checks highlight explicit time expressions, selected question openings, and option changes with dependent rules. Judge eligibility and construct changes in context.

```bash
ep surveys audit original.ep --proposals proposals.json -o review.json
ep surveys apply-review original.ep review.json --accept hours --accept fare -o revised.ep
ep validate --file revised.ep
```

An alternative producer is `ep surveys audit original.ep --model MODEL -o review.json`, which runs a model interview. In Python use `survey.review_questionnaire(model=model)` or `survey.review_questionnaire(proposals=findings)`, then `survey.apply_review(review, accepted=["hours"])`. The Python methods return a report and a revised survey respectively.

The local review UI opens with `ep surveys review original.ep --findings review.json`. Select individual edits and download the revised Survey JSON. On the CLI use repeated `--accept` or `--accept-all` for all actionable findings. A changed source requires a new review.

## Bulk edits

For already-approved edits, supply an object mapping each question name to the same fields accepted by `update-question --patch`. One invalid patch rejects the batch before saving.

```bash
ep surveys update-questions original.ep --patches '{"hours":{"question_text":"Which hours work for you?"},"notes":{"question_text":"Any other comments?"}}' -o revised.ep
```

Python callers can use `revised = survey.update_questions(patches)`. For renames that affect routing or pinned choices, use the dedicated question or option rename command.
