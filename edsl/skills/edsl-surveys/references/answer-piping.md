# Pipe a write-in answer and list matching matrix rows

Ask where someone shopped and which services they tried. Repeat the store
name and only the services marked Yes in the follow-up. Keep the source
questions on an earlier page so their answers are available.

```python
from edsl import QuestionFreeText, QuestionMatrix, QuestionMultipleChoiceWithOther, Survey

survey = Survey([
    QuestionMultipleChoiceWithOther(
        question_name="store", question_text="Which store did you visit?",
        question_options=["East", "West", "Other"],
    ),
    QuestionMatrix(
        question_name="used", question_text="Which services did you try?",
        question_items=["Delivery", "Pickup", "Returns"], question_options=["Yes", "No"],
    ),
    QuestionFreeText(
        question_name="followup",
        question_text=(
            'Store [{{ store.answer | selected_choice(["Other"], true) | verbatim }}]. '
            'Services [{{ used.answer | matrix_rows_for("Yes", ["Delivery", "Pickup", "Returns"]) | verbatim }}]. '
            'How was your visit?'
        ),
    ),
])
survey.git.save("visits.ep", sync_coop=False)
```

Save these cases as `visits.json`.

```json
{"cases":[
  {"name":"regular choice","answers":{"store":"West","used":{"Pickup":"Yes","Delivery":"No"}},
   "checks":[{"question":"followup","expect_text":["Store [West]", "Services [Pickup]"]}]},
  {"name":"entered store","answers":{"store":"Other: Hill Road","used":{"Returns":"Yes","Pickup":"No","Delivery":"Yes"}},
   "checks":[{"question":"followup","expect_text":["Store [Hill Road]", "Services [Delivery, Returns]"],"forbid_text":["Other: Hill Road"]}]}
]}
```

```bash
ep surveys show visits.ep
ep surveys check-prompts visits.ep --cases visits.json
```

With `selected_choice(["Other"])`, the second store renders as Other.
Use `selected_choice(["Other"], true)` for the entered value and
`write_in_text("Other")` for just the comment, blank on ordinary choices.
Pass all write-in labels for a question with several named fields. Keep
`verbatim` last so participant text containing braces stays literal.

For a checkbox list with fixed labels, use
`{{ stores.answer | selected_choices(["West", "East", "Other"], ["Other"], true) | verbatim }}`
in a later question. The first list specifies display order, the second
names write-ins and the last argument substitutes entered details.
For `["Other: Hill Road", "West"]` this renders `West, Hill Road`.
Set the last argument to `false` to show `West, Other`. Use a separate
page after the checkbox. Test the empty list and a reversed click order
with `ep surveys check-prompts`.

For a QSF import, `SelectedChoicesForAnswer/8` refers to the source column
ID 8. Check the column label and row order after reopening. The filter
lists matching rows in the order supplied, independent of the order in
which the respondent answered. A text-entry matrix uses two IDs in
`ChoiceTextEntryValue/4/8`. Look for the free-text cell for row 4, column
8 in the saved survey. Check both IDs even if the labels repeat.

## Recall a name from a side-by-side table

For “ask about the person named in the second row,” identify the stable
row key before shuffling the table. Submit the source page first.
For a table named `team` with the row key `colleague`, column key `details`
and text field key `name`, construct the follow-up as follows.

```python
from edsl import QuestionFreeText

follow = QuestionFreeText(
    question_name="contribution",
    question_text='What did {{ (team.answer if team is defined else none) | table_entry("colleague", "details", "name") | verbatim }} contribute?',
)
answers = {"colleague": {"details": {"name": "Sam {{ 2*3 }}"}}}
assert follow.render({"team": {"answer": answers}}).question_text == "What did Sam {{ 2*3 }} contribute?"
```

Use the column and field keys from `question_columns`. Check the prompt
after an edit and with the source skipped. A skipped or absent field
contributes an empty string. Add a skip rule if the question would
make no sense without a name.

## Recall a rating or a first choice

Put the source on an earlier page. For a single-answer matrix use
`{{ used.answer | matrix_answer("Delivery", {"Yes": "1", "No": "0"}) | verbatim }}`.
Use the stored row key, even when the displayed label changes. Map each
scale label to itself to show the actual wording. On QSF import,
`ChoiceGroup/SelectedAnswers/4` uses the label and `SelectedAnswerRecode/4`
uses the explicit scale code for the selected column in row 4. Reverse the
row order and test Yes, No and a skipped row. Expect 1, 0 and blank.

To offer a second rating, give each follow-up row a fixed key and put
the earlier score in its `item_labels` text. To start all rows at Keep,
include Keep as an actual column and set the matrix Humanize entry to
`{"preselection":{"rules":[{"match":{"type":"all"},"option":{"type":"text","value":"Keep"}}]}}`.
Verify the initial selection and a changed answer on the respondent page.

For a full two-item ranking, use
`{{ topics.answer | first_ranked_choice(["Arts", "Sports"]) | verbatim }}`.
Test a reversed order and a skipped question. Both the ordered EDSL
labels and Coopr's positions by label give Sports when Sports ranks first.
For an optional source use `(topics.answer if topics is defined else none)`
as the filter input.

## Rank names by an earlier matrix answer

Ask for two names. Ask whether the respondent has met each person. Rank
only the people they have met, then ask how they met the first person
in the ranking. Keep each person's key even if the two names match.
This example requires both names and a full answer to the matrix.

```python
from edsl import QuestionFreeText, QuestionMatrix, QuestionRank, Survey
from edsl.surveys.rules.matrix import matrix_column_condition

names = [QuestionFreeText(k, "Name " + k) for k in ("first", "second")]
status = QuestionMatrix(
    question_name="status", question_text="Have you met each person?",
    question_items=["a", "b"], question_options=["Yes", "No"],
    item_labels={"a": "{{ first.answer | verbatim }}", "b": "{{ second.answer | verbatim }}"},
)
eligible = "(['a'] if status.answer['a'] == 'Yes' else []) + (['b'] if status.answer['b'] == 'Yes' else [])"
rank = QuestionRank(
    question_name="familiar", question_text="Rank the people you have met.",
    question_options="{{ " + eligible + " }}", use_code=False,
    option_labels=status.item_labels,
)
winner = "familiar.answer | first_ranked_choice(" + eligible + ")"
about = QuestionFreeText(
    "about", "How did you meet {{ ({'a': first.answer, 'b': second.answer}).get("
    + winner + ", '') | verbatim }}?",
)
survey = Survey([*names, status, rank, about])
for key in ("familiar", "about"):
    survey.add_skip_rule(key, matrix_column_condition(status, "Yes", "==", 0))

saved = Survey.from_dict(survey.to_dict())
answers = {"first": {"answer": "Alex"}, "second": {"answer": "Alex"},
           "status": {"answer": {"a": "Yes", "b": "Yes"}}}
assert saved["familiar"].render(answers).question_options == ["a", "b"]
answers["second"]["answer"] = "Lee"
answers["familiar"] = {"answer": ["b", "a"]}
assert saved["about"].render(answers).question_text == "How did you meet Lee?"
answers["status"]["answer"]["a"] = "No"
assert saved["familiar"].render(answers).question_options == ["b"]
```

Try two No answers and confirm both follow-ups are skipped. For a QSF
that permits blank fields, also test an empty form, a single eligible
row and a changed rating. After a backtrack, check that the new set
of names is displayed and an old order is never applied to new names.

## Totals and card sorts

For a running total of previous entries, use
`{{ [cost.answer, tax.answer] | answer_sum }}` on a later page. Test
0.10 plus 0.20, a zero entry and a missing input. The expected results
are 0.3, the other entry and a blank respectively. The filter accepts
up to 128 ordinary decimal numbers of at most 64 characters each. Use
a period as the decimal separator and omit currency symbols. A supplied
formula is never evaluated. An imported sum of choice recodes uses the
explicit code of each selected option.

For a price list, ask for a number named `price` on a separate page.
Give the next matrix stable keys such as `offer_low` and `offer_high`.
Set their `item_labels` to `${{ price.answer | answer_scale("0.1", places=2) }}`
and `${{ price.answer | answer_scale("0.2", places=2) }}`.
Test 10.05, then edit the price to zero. Expect $1.01 and $2.01 first,
then two $0 labels with separately saved answers. For an optional input
use `(price.answer if price is defined else none)` as the filter input.
Missing or nonnumeric inputs produce a blank number.

For a unit conversion, `{{ amount.answer | answer_scale("10", subtract_from="100", divisor="2", places=0) }}`
multiplies by ten, subtracts that result from 100, divides by two and
rounds to a whole number. Division requires rounding. Ties round away
from zero. Check `answer_piping_questions` in the CLI receipt.

For [a card sort](group-rank.md) that permits one placement in total,
use `{{ priorities.answer | single_ranked_choice | verbatim }}` on the
next page. Zero or multiple placements render blank.

## Confirm one selection

For a brief asking respondents to confirm their earlier selection, use
a single-choice question named `pick`. On a separate page, create another
`QuestionMultipleChoice` with `question_options="{{ [pick.answer] }}"`.
This makes one option and leaves confirmation to the respondent.
If the first question is optional, skip the second for an absent or
empty answer. A QSF import supplies that guard. Check
`ep surveys show survey.ep` for `answer_piping_questions`.

Test reopening the page after choosing `001`. Expect exactly one label,
including its leading zeros. In a repeated block, skip the next pick
and verify the previous label never reappears. Use a separate question
name for each visit and reference the matching name in each template.

## Pick a favorite from a checkbox with Other

Put the selection and the favorite on separate pages. For a checkbox
named `stores` with one write-in labeled `Other`, give the second
`QuestionMultipleChoice` this option template.

```jinja
{{ stores.answer | map('selected_choice', ["Other"]) | list }}
```

If the first answer is a radio selection, use
`{{ [stores.answer | selected_choice(["Other"])] }}`. The list preserves
one option. Use the exact Other label, including punctuation. For example,
submitting `["East", "Other: West"]` offers `East` and `Other`. The detail
`West` stays on the source. Skip the favorite when the selection is empty
or the source is hidden. Reopen the page and check the same options,
then change the answer and confirm that removed labels disappear.

## Rank the three items selected earlier

Ask for exactly three stores. On the next page show only those stores
in a drag ranking. Use a separate page so the checkbox answer is available.
For Humanize, configure `initial_ranking="empty"` on the ranking so the
respondent actively supplies an order.

```python
from edsl import QuestionCheckBox, QuestionRank, Survey

survey = Survey([
    QuestionCheckBox(
        question_name="stores", question_text="Select three stores you visited.",
        question_options=["Farm", "Market", "Deli", "Bakery"],
        min_selections=3, max_selections=3,
    ),
    QuestionRank(
        question_name="preference", question_text="Rank those stores, favorite first.",
        question_options="{{ stores.answer }}", num_selections=3,
    ),
])
survey.git.save("stores.ep", sync_coop=False)
saved = Survey.git.load("stores.ep", sync_coop=False)
for selected in (["Market", "Deli", "Farm"], ["Farm", "Bakery", "Deli"]):
    rank = saved["preference"].render({"stores": {"answer": selected}})
    assert rank.question_options == selected and rank.num_selections == 3
```

To ask for a single favorite, use `QuestionMultipleChoice` with the same
options template and omit `num_selections`. If the first question is
optional, skip the follow-up when no labels were selected.

## Ask why each row was a priority

Cap a column with `column_limits`. Use the same label for the submitted
row and its follow-up condition. This keeps the field attached to the
correct row after shuffling.

```python
from edsl import QuestionCheckboxMatrix, QuestionFreeText, Survey

grid = QuestionCheckboxMatrix(
    question_name="priorities",
    question_text="Choose up to two top priorities.",
    question_items=["Cost", "Quality", "Speed"],
    question_options=["Top", "Secondary"],
    exclusive_options=["Top", "Secondary"],
    column_limits={"Top": 2},
)
survey = Survey([grid])
for label in grid.question_items:
    name = "why_" + label.lower()
    survey.add_question(QuestionFreeText(question_name=name, question_text=f"Why is {label} a priority?"))
    selected = f'priorities.answer is mapping and "Top" in priorities.answer.get("{label}", [])'
    survey.add_skip_rule(name, "'{{ " + selected + " }}' != 'True'")
```

Test with no priorities, then with two priorities. Change one selection
and confirm that only its follow-up disappears. A third top priority
must fail validation. For a QSF, inspect `data.matrix_entry_forms` to
match the generated names to the source row IDs.
