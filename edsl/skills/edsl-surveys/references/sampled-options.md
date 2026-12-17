# Sample three answer options and branch on the selected choice

A café wants each customer to see three of four drinks, in random order.
Ask a follow-up only if they choose Mint. Everyone gets a final comment box.

Use one multiple-choice question with `option_sample_size=3`. Draw without
replacement when the question is reached. The respondent selects one drink.
The sample size controls how many drinks they see. This design gives each
drink an equal chance, with no shared counts across customers.

## Build the survey

Run these commands in a fresh directory. The rule uses the drink name
because the first position can hold any of the four drinks.

```sh
ep surveys create --question-type multiple_choice --question-name drink --question-text "Which drink would you try?" --option Mint --option Ginger --option Peach --option Lemon --option-sample-size 3 --use-code --output menu.ep
ep surveys add-question menu.ep --question-type free_text --question-name why --question-text "What appeals to you about Mint?"
ep surveys add-question menu.ep --question-type free_text --question-name finish --question-text "Any other comments?"
ep surveys add-skip-rule menu.ep --question why --expression "{{ drink.answer }} != 'Mint'"
ep surveys show menu.ep
```

Check that `data.questions[0].question_options` contains all four drinks
and `data.questions[0].option_sample_size` is three. The same flag works
on `ep surveys add-question`. Omit it for a full list. Keep the sample
separate from pinned options and fixed key-to-label mappings.

## Check the saved rule and actual draws

Test every possible answer. Then run a local model that always returns
code zero for the drink. Check that the code resolves to the first
displayed drink and replay each sample from its recorded seed.

```python
import random
from edsl import Model, Survey

menu = Survey.git.load("menu.ep", sync_coop=False)
pool = menu["drink"].question_options
assert len(pool) == 4 and menu["drink"].option_sample_size == 3
for drink in pool:
    target = menu.next_question("drink", {"drink.answer": drink})
    assert target.question_name == ("why" if drink == "Mint" else "finish")

def reply(user_prompt, system_prompt, files_list):
    return "0" if "Which drink" in user_prompt else "Good"

results = menu.by(Model("test", func=reply)).run(
    n=4, cache=False, disable_remote_cache=True, disable_remote_inference=True,
    progress_bar=False, stop_on_exceptions=True,
)
assert len(results) == 4
for row in results:
    draw = row["randomization"]
    shown = draw["option_orders"]["drink"]
    assert shown == random.Random(draw["option_seeds"]["drink"]).sample(pool, 3)
    assert row.answer["drink"] == shown[0]
    assert (row.answer.get("why") == "Good") == (shown[0] == "Mint")
    assert row.answer["finish"] == "Good"
```

In a Humanize preview, refresh the question before answering and confirm
that the same three options remain in the same order. A missing Mint
answer cannot tell you whether Mint appeared. Check the recorded choices
before interpreting a selection rate.

## Number the selected pictures

Show three photos drawn from four. Ask the respondent to pick two and
enter a number beside each of those two on the next page. Allow ties.
Use a checkbox for the draw and one guarded numerical question per key.
The draw controls which photos appear. The selection limits control how
many answers to accept.

```python
from edsl import QuestionCheckBox, QuestionNumerical, Survey

keys = ["dawn", "noon", "dusk", "night"]
photos = QuestionCheckBox(
    "photos", "Choose two photos", keys,
    option_sample_size=3, min_selections=2, max_selections=2,
    option_content={key: [{"field": key}] for key in keys},
)
entries = [
    QuestionNumerical("rank_" + key, "Enter a number for ![]({{ scenario." + key + " }})")
    for key in keys
]
survey = Survey([photos, *entries])
survey.add_question_group("rank_dawn", "rank_night", "numbers")
for key in keys:
    survey.add_skip_rule("rank_" + key, repr(key) + " not in {{ photos.answer }}")

saved = Survey.from_dict(survey.to_dict())
answers = {"photos.answer": ["night", "noon"]}
assert saved.next_question("photos", answers).question_name == "rank_noon"
assert saved.next_question("rank_noon", answers).question_name == "rank_night"
```

Attach a scenario with one image `FileStore` per key using
`survey.by(scenario)`. The same field supplies both appearances of each
photo. Keep the keys fixed and distinct, use uncoded answers, and omit
exclusive options, groups, custom labels and defaults. When testing, save
the draw, resume it and check that unselected keys have no number.
Use a rank question when the task requires a strict ordering.

## Confirm a lowest or highest number

Continue the photo example on a separate page. Use the same picture bank.
Restrict comparisons to the current selection even if earlier answers are
still available. Group by numeric value and keep all pictures in the
first group for the lowest number. For the highest, replace
`groupby(0) | first` with `groupby(0) | last`. Require each selected
number before showing this page.

```python
from edsl import QuestionMultipleChoice

rows = [
    f'[(rank_{key}.answer | default(none)) if "{key}" in photos.answer else none, "{key}"]'
    for key in keys
]
lowest = QuestionMultipleChoice(
    question_name="favorite", question_text="Confirm your first choice",
    question_options="{{ [" + ", ".join(rows) +
        '] | selectattr(0, "number") | groupby(0) | first | last | map(attribute=1) | list }}',
    option_content=photos.option_content, use_code=False,
)
survey.add_question(lowest)
context = {"photos": {"answer": ["night", "noon"]},
           "rank_night": {"answer": 1}, "rank_noon": {"answer": 1},
           "rank_dawn": {"answer": 0}}
assert lowest.render(context).question_options == ["noon", "night"]
```

Here the earlier zero for dawn is ignored because dawn is no longer
selected. For a QSF import check `data.rank_extremes` and confirm the
study's tie policy. The output includes all ties in source order.
