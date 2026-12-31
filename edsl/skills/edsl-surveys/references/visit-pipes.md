# Shuffle visits and repeat a name from the previous page of each visit

Ask about a café and a park in random order. On the first page for each
place, ask who was there. On the second, ask what that person did there.
Each follow-up must use the name entered for its own place.

Give each visit its own answer names. Put the input and follow-up on
separate pages in one block. Shuffle the blocks as units. Use the
`verbatim` filter so a name containing template syntax stays literal.

```python
import json
from pathlib import Path
from edsl import QuestionFreeText, Survey
from edsl.coop.coop_humanize_schema import validate_humanize_schema

questions, blocks = [], {}
for place in ("cafe", "park"):
    who, action = place + "_who", place + "_action"
    blocks[place] = [who, action]
    person = "{{ (" + who + ".answer | default('', true)) | verbatim }}"
    questions.extend([
        QuestionFreeText(question_name=who, question_text=f"Who was at the {place}?"),
        QuestionFreeText(question_name=action,
                         question_text=f"What did {person} do at the {place}?"),
    ])

survey = Survey(questions)
for q in questions:
    survey.add_question_group(q.question_name, q.question_name, q.question_name + "_page")
survey = survey.randomize_block_order("visits", blocks)
survey.git.save("visits.ep", sync_coop=False)
Path("visits.json").write_text(json.dumps({"survey": {"presentation": "group"}}))
saved = Survey.git.load("visits.ep", sync_coop=False)
validate_humanize_schema(saved, json.loads(Path("visits.json").read_text()))

people = {"cafe": "Alex", "park": "Jo {{ cafe_who.answer }}"}
orders = {tuple(saved.draw_question_plan(order_seed=i)["order"]) for i in range(24)}
assert orders == {
    (*blocks["cafe"], *blocks["park"]),
    (*blocks["park"], *blocks["cafe"]),
}
for order in orders:
    answers = {}
    for who, action in zip(order[::2], order[1::2]):
        place = who.split("_")[0]
        answers[who] = {"answer": people[place]}
        prompt = saved[action].render(answers).question_text
        assert prompt == f"What did {people[place]} do at the {place}?"
```

Inspect the groups with `ep surveys show visits.ep`. Use `visits.json`
when humanizing. Preview both orders and enter different names on the
two visits. If the answer is optional, decide whether to skip the
follow-up or supply fallback wording for a blank name.

For a Qualtrics import, match the source and follow-up by flow ID, block
ID and loop row in the import report. Check that the name was submitted
before its follow-up appeared. A [same-page condition](live-loop-rows.md)
can reveal a question while someone is typing or choosing an answer.
It does not submit the name for piping.

## Quote the reply on the active route

Ask one of two questions, then quote the reply. Both values might still
exist after an edit. Check the route first. When a randomizer selects
the route, read its original saved answer in both the skip rule and the
recap. Never draw again to render a prompt.

```python
from edsl import QuestionFreeText, QuestionMultipleChoice, Survey

route = QuestionMultipleChoice(
    question_name="place", question_text="Where did you go?",
    question_options=["Cafe", "Park"],
)
cafe = QuestionFreeText(question_name="cafe", question_text="Who was at the cafe?")
park = QuestionFreeText(question_name="park", question_text="Who was at the park?")
reply = (
    "{{ (cafe.answer if place.answer == 'Cafe' and cafe is defined and cafe.answer is string "
    "else park.answer if place.answer == 'Park' and park is defined and park.answer is string "
    "else 'the other person') | verbatim }}"
)
recap = QuestionFreeText(question_name="recap", question_text="What did " + reply + " say?")
survey = Survey([route, cafe, park, recap])
survey.add_skip_rule("cafe", "{{ place.answer }} != 'Cafe'")
survey.add_skip_rule("park", "{{ place.answer }} != 'Park'")
saved = Survey.from_dict(survey.to_dict())
answers = {"place": {"answer": "Cafe"}, "park": {"answer": "Jo"}}
assert saved["recap"].render(answers).question_text == "What did the other person say?"
answers["cafe"] = {"answer": "Alex {{ place.answer }}"}
assert saved["recap"].render(answers).question_text == "What did Alex {{ place.answer }} say?"
answers["place"] = {"answer": "Park"}
assert saved["recap"].render(answers).question_text == "What did Jo say?"
```

An unanswered route uses neutral wording. Put the recap after the page
collecting the reply.
