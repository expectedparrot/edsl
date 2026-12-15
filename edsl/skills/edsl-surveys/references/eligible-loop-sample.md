# Sample two drinks from the drinks checked earlier

Ask which drinks a person tried, then ask about up to two of those drinks
in random order. Each drink should have the same chance of appearing
among the ones that person checked. No study-wide counters are needed.
To sample drinks they **didn't** try, change each membership test to
`not in` and check against the complement of the selection. In that
version an empty selection leaves every drink eligible.

Shuffle all candidates once. Keep the checked drinks in that order and
take the first two. If you draw two before filtering, someone who checked
Tea and Juice could get just Tea because Coffee took the second slot.

## Build the survey

Keep the respondent-facing labels separate from the block IDs. Compute
the ordered selection once before the follow-ups. Every question in a
drink's block uses the same skip condition. Leave `sample_size` unset on
the full shuffle so every candidate has a position.

```python
from edsl import QuestionCheckBox, QuestionCompute, QuestionFreeText, Survey

drinks = {"tea": "Tea", "coffee": "Coffee", "juice": "Juice"}
tried = QuestionCheckBox(
    question_name="tried", question_text="Which drinks did you try?",
    question_options=list(drinks.values()),
)
picked = QuestionCompute(
    question_name="picked", result_type="json",
    question_text="""{{ ([
        [run.block_positions['drinks']['tea'], 'tea'] if 'Tea' in (tried.answer or []) else none,
        [run.block_positions['drinks']['coffee'], 'coffee'] if 'Coffee' in (tried.answer or []) else none,
        [run.block_positions['drinks']['juice'], 'juice'] if 'Juice' in (tried.answer or []) else none
    ] | select | sort | map(attribute=1) | list)[:2] | tojson }}""",
)
blocks = {key: [key + "_taste", key + "_price"] for key in drinks}
questions = [tried, picked]
for key, (taste, price) in blocks.items():
    questions.extend([
        QuestionFreeText(question_name=taste, question_text=f"How did {drinks[key]} taste?"),
        QuestionFreeText(question_name=price, question_text=f"What did {drinks[key]} cost?"),
    ])
survey = Survey(questions)
survey.randomize_block_order("drinks", blocks)
for key, names in blocks.items():
    for name in names:
        survey.add_skip_rule(name, repr(key) + " not in {{ picked.answer }}")
survey.git.save("drinks.ep", sync_coop=False)
```

## Check the saved survey

Reopen the file. Try all eight checkbox answers against all six orders.
Compare the recorded IDs and the questions that survive the skip rules.
In particular, checking only the last drink in the plan must still show
both of its questions.

```python
from itertools import combinations, permutations
from edsl import Survey
from edsl.surveys.question_plan import block_positions

saved = Survey.git.load("drinks.ep", sync_coop=False)
keys = ("tea", "coffee", "juice")
orders = set()
for seed in range(100):
    plan = saved.draw_question_plan(order_seed=seed)
    order = tuple(plan["block_order"]["drinks"])
    if order in orders:
        continue
    orders.add(order)
    for n in range(4):
        for checked in combinations(keys, n):
            context = {
                "tried": {"answer": [key.title() for key in checked]},
                "run": {"block_positions": block_positions(plan["block_order"])},
            }
            picked = saved["picked"].answer_question_directly(context)["answer"]
            expected = [key for key in order if key in checked][:2]
            assert picked == expected
            visible = [
                name for name in plan["order"] if name not in ("tried", "picked")
                and not saved.rule_collection.skip_question_before_running(
                    saved.question_names.index(name), {"picked.answer": picked}
                )
            ]
            assert visible == [key + suffix for key in expected for suffix in ("_taste", "_price")]
    if len(orders) == 6:
        break
assert orders == set(permutations(keys))
```

Run `ep surveys show drinks.ep` to inspect the full block order. For a
Qualtrics Loop & Merge import, use the assignment's `selection_question`
to find the ordered source IDs. Compare those IDs with actual exposure
when checking a completed interview. An early exit may shorten the visit.

## Shuffle pages within each eligible section

Suppose taste and price are separate pages and either can come first.
Reopen the example and add one inner order per drink. Leave the outer
order and the selection step intact. Prefix each page ID with its drink
so IDs stay unique across orders. A drink that was skipped can still
have a planned page order. Check which pages survive the skip rules.

```python
from itertools import combinations
from edsl import Survey
from edsl.surveys.question_plan import block_positions

survey = Survey.git.load("drinks.ep", sync_coop=False)
keys = ("tea", "coffee", "juice")
for key in keys:
    survey.randomize_block_order(key + "_pages", {
        key + "_" + topic: [key + "_" + topic] for topic in ("taste", "price")
    })
survey.git.save("drink_pages.ep", sync_coop=False)
saved = Survey.git.load("drink_pages.ep", sync_coop=False)
seen = set()
for seed in range(512):
    plan = saved.draw_question_plan(order_seed=seed)
    draws = plan["block_order"]
    signature = tuple(plan["order"])
    if signature in seen:
        continue
    seen.add(signature)
    for n in range(4):
        for checked in combinations(keys, n):
            context = {
                "tried": {"answer": [key.title() for key in checked]},
                "run": {"block_positions": block_positions(draws)},
            }
            picked = saved["picked"].answer_question_directly(context)["answer"]
            assert picked == [key for key in draws["drinks"] if key in checked][:2]
            expected = [page for key in picked for page in draws[key + "_pages"]]
            visible = [
                name for name in plan["order"] if name not in ("tried", "picked")
                and not saved.rule_collection.skip_question_before_running(
                    saved.question_names.index(name), {"picked.answer": picked}
                )
            ]
            assert visible == expected
    if len(seen) == 48:
        break
assert len(seen) == 48
```

The check covers all six section orders and both page orders in each
section, for 48 plans and eight possible answers per plan. With several
questions per page, put their names together in that page's inner block.

## Form variation

When people type names instead of checking boxes, draw **slot IDs**.
Keep each answer in its own field. Use the slot's text only to render
the question. The example below tries a gap and a repeated name. It
also samples from three filled slots and verifies the first two in the
saved order.

```python
from edsl import QuestionCompute, QuestionFreeText, Survey
from edsl.surveys.question_plan import block_positions

slots = ["first", "second", "third"]
fields = [QuestionFreeText(question_name=s, question_text=f"Enter the {s} name.") for s in slots]
pairs = [
    f"[run.block_positions['people']['{s}'], '{s}'] if {s}.answer else none"
    for s in slots
]
picked = QuestionCompute(
    question_name="picked", result_type="json",
    question_text="{{ ([" + ", ".join(pairs) + "] | select | sort | map(attribute=1) | list)[:2] | tojson }}",
)
follow = [
    QuestionFreeText(question_name="ask_" + s, question_text="How did you meet {{ " + s + ".answer | verbatim }}?")
    for s in slots
]
survey = Survey([*fields, picked, *follow])
survey.randomize_block_order("people", {s: ["ask_" + s] for s in slots})
for s in slots:
    survey.add_skip_rule("ask_" + s, repr(s) + " not in {{ picked.answer }}")
survey.git.save("people.ep", sync_coop=False)
saved = Survey.git.load("people.ep", sync_coop=False)
plan = saved.draw_question_plan(order_seed=17)
for names in [["Ada", "", "Ada"], ["Ada", "Lin", "Roy"], ["", "", ""]]:
    context = {s: {"answer": name} for s, name in zip(slots, names)}
    context["run"] = {"block_positions": block_positions(plan["block_order"])}
    actual = saved["picked"].answer_question_directly(context)["answer"]
    assert actual == [s for s in plan["block_order"]["people"] if context[s]["answer"]][:2]
    for s in actual:
        assert saved["ask_" + s].render(context).question_text == f"How did you meet {context[s]['answer']}?"
```
