# Shuffle pages with a hidden field assignment

Ask about pickup and delivery in either order. Shuffle a step that sets a
campaign code alongside the two pages. Ask for feedback on the campaign
after all three steps. Neither page reads the code because it may still be
unset when that page appears.

## Build and check the survey

Use one block per step. Keep the feedback outside the shuffle and omit
`--sample-size` so the hidden step always runs.

```sh
ep surveys create --question-type free_text --question-name pickup --question-text "How was pickup?" --output campaign.ep
ep surveys add-question campaign.ep --question-type compute --question-name campaign --question-text "summer" --param result_type=text
ep surveys add-question campaign.ep --question-type free_text --question-name delivery --question-text "How was delivery?"
ep surveys add-question campaign.ep --question-type free_text --question-name feedback --question-text 'Any feedback on the {{ campaign.answer }} campaign?'
ep surveys set-block-order campaign.ep --name steps --blocks '{"store":["pickup"],"code":["campaign"],"home":["delivery"]}'
ep surveys show campaign.ep
```

Check all six orders of the saved steps. The respondent sees two possible
page orders. The hidden step never adds a third page.

```python
from itertools import permutations
from edsl import Model, Survey

survey = Survey.git.load("campaign.ep", sync_coop=False)
plans = {tuple(survey.draw_question_plan(order_seed=i)["order"]) for i in range(64)}
assert plans == {order + ("feedback",) for order in permutations(["pickup", "campaign", "delivery"])}
result = survey.by(Model("test", canned_response="ok")).run(
    cache=False, disable_remote_inference=True, disable_remote_cache=True,
    progress_bar=False, stop_on_exceptions=True,
)[0]
assert result.answer["campaign"] == "summer"
assert all(result.answer[name] == "ok" for name in ("pickup", "delivery", "feedback"))
```

## Inspect a QSF import

Check `data.shuffled_literal_writes` in `ep surveys import-qsf`.
Match `parent_flow_id` to the full block shuffle and `fields` to the hidden
answers. If the shuffle sits inside a branch, test both routes. On the
skipped route the marker is unanswered and the imported field is blank.

If two assignments can write the same field, the order can change the
result. See [shuffled field assignments](field-shuffles.md) for that design.
