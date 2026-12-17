# Divide 100 points between two earlier answers

Ask for two project names. On the next page, let respondents split 100
points between the projects. Allow the same name twice. Preserve which
project received each amount, including when one gets zero.

Use stable keys for the amounts and put the earlier answers in
`option_labels`. The `verbatim` filter preserves text such as `{{ city }}`.
Use a separate page for the budget so both answers have been submitted.

## Build and save

Run these commands in a fresh directory. Without a page group each
question has its own page in question presentation mode.

```sh
ep surveys create --question-type free_text --question-name project_a --question-text "First project?" --output projects.ep
ep surveys add-question projects.ep --question-type free_text --question-name project_b --question-text "Second project?"
ep surveys add-question projects.ep --question-type budget --question-name split --question-text "Divide 100 points between your projects." --budget-sum 100 --option first --option second --option-label 'first={{ project_a.answer | verbatim }}' --option-label 'second={{ project_b.answer | verbatim }}'
ep surveys show projects.ep
```

## Reopen and check

The model supplies amounts in option order. The stored answer pairs each
amount with its key. Check the pairing before using the amounts downstream.

```python
from edsl import Survey
from edsl.questions.exceptions import QuestionAnswerValidationError

survey = Survey.git.load("projects.ep", sync_coop=False)
for a, b in [("Park", "School"), ("Park", "Park"), ("{{ city }}", "")]:
    item = survey["split"].render({"project_a": {"answer": a}, "project_b": {"answer": b}})
    assert item.option_labels == {"first": a, "second": b}
    model = item.create_response_model()
    for amounts in ([25, 75], [100, 0], [0, 100]):
        checked = model(answer=amounts).answer
        assert item._translate_answer_code_to_answer(checked, {}) == [
            {"first": amounts[0]}, {"second": amounts[1]}
        ]
    try:
        model(answer=[25, 70])
    except QuestionAnswerValidationError:
        pass
    else:
        raise AssertionError("Accepted a total of 95")
```

For a Qualtrics import, match each original choice ID to its budget key
in `data.choice_keys`. Review the source's input limits and optional
response settings. A skipped source may leave a blank label. Verify
whether the new survey should skip the entire budget in that case.

## Carry a payment into a later round

For a fixed-order budget called \`payments\` with the key \`first\` at index
zero, use \`{{ payments.answer | budget_amount('first', 0) }}\` in a
\`QuestionCompute\` named \`paid\` with \`result_type="text"\`. A keyed answer
can arrive in any order. Only positional model answers use the index.

To subtract a payment from 80, use
\`{{ paid.answer | answer_scale(1, 80) if paid.answer != '' else 80 }}\`
in a second compute named \`balance\`. Show \`{{ balance.answer }}\` on the
next page. This example treats blanks as no payment. Check the source
for a separate late fee or a branch that sets negative balances to zero.
Use a fresh name per round and compare each intermediate result with a
hand calculation. For an import, follow the flow IDs and field names in
\`data.budget_calculations\` and compare the saved source choice IDs.

For an ordered test on a contact field, inspect `comparison_inputs` on
the corresponding `data.budget_calculations` entry. Supply the exact
scenario key, even if a similarly spelled field already exists. Blank
or nonnumeric text fails the ordered test. Check the original amount
and the updated balance on both sides of the cutoff. For a numeric
embedded field, an explicitly empty ordered threshold appears under
`blank_thresholds` and that comparison evaluates to false. Verify the
intended cutoff with the author. Missing and null operands need review.

When building a fee rule, write the cutoff explicitly. For example,
`{{ 5 if balance.answer != '' and (balance.answer | float) > 10 else 0 }}`
charges 5 only above 10. Check a blank balance, 0, 10 and 10.01.

## Set limits on individual budget amounts

To divide 100 units across three programs with a minimum of 1 and a
maximum of 80 per program, use `QuestionBudget` with `budget_sum=100`,
`min_value=1` and `max_value=80`. The bounds are inclusive whole numbers.
Typed amounts may be fractional. Each allocation must respect both the
individual limits and the total. A skipped optional question is empty.
Leaving one amount blank counts as zero and fails a positive minimum.

```sh
ep surveys create --question-type budget --question-name shares \
  --question-text "Allocate across the programs." \
  --option parks --option roads --option schools \
  --budget-sum 100 --min-value 1 --max-value 80 --output shares.ep
```

Reopen the survey and check both endpoints and two invalid splits that
still sum to 100.

```python
from edsl import Survey

shares = Survey.git.load("shares.ep", sync_coop=False)["shares"]
validate = shares.create_response_model()
assert validate(answer=[1, 19, 80]).answer == [1, 19, 80]
for split in ([0, 20, 80], [1, 18, 81]):
    try:
        validate(answer=split)
    except ValueError:
        continue
    raise AssertionError(split)
```

For QSF text boxes with `ChoicesTotal` and `EnforceRange` enabled,
`ep surveys import-qsf` lists limits that further restrict the total in
`data.budget_limits`. Check the source question ID, the EDSL names and
the saved range. Impossible ranges, ambiguous totals and active custom
comparisons need separate review.

For a horizontal bar or slider with conflicting totals, get the author's
decision. To impose one listed sum, copy the question's record from
`data.scale_totals`, set `independent` to `false`, add the integer `total`
and pass the question ID to record mapping with `--scale-totals confirmed.json`.
Review the resulting budget sliders in Coopr. They run from zero to
the chosen sum and omit bar styling and endpoint captions. For independent
controls set `independent` to `true` and omit `total`.
