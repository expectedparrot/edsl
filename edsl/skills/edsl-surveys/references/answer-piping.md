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

For a QSF import, `SelectedChoicesForAnswer/8` refers to the source column
ID 8. Check the column label and row order after reopening. The filter
lists matching rows in the order supplied, independent of the order in
which the respondent answered. A text-entry matrix uses two IDs in
`ChoiceTextEntryValue/4/8`. Look for the free-text cell for row 4, column
8 in the saved survey. Check both IDs even if the labels repeat.

For a running total of previous entries, use
`{{ [cost.answer, tax.answer] | answer_sum }}` on a later page. Test
0.10 plus 0.20, a zero entry and a missing input. The expected results
are 0.3, the other entry and a blank respectively. The filter accepts
up to 128 ordinary decimal numbers of at most 64 characters each. Use
a period as the decimal separator and omit currency symbols. A supplied
formula is never evaluated. An imported sum of choice recodes uses the
explicit code of each selected option.

For [a card sort](group-rank.md) that permits one placement in total,
use `{{ priorities.answer | single_ranked_choice | verbatim }}` on the
next page. Zero or multiple placements render blank.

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
