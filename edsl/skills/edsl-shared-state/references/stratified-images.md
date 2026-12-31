# Balance images within each store and reuse the selected image

Ask which store the shopper visited. East and West have two different
posters each. Balance exposure separately at each store. Show the same
poster in a rating question and a follow-up.

## Build and save

Use one guarded reservation per store. Both stores can return code `0`.
Use the store to translate that local code to a position in the shared list
of posters. Reject a missing or invalid code before using it as an index.

```python
from edsl import QuestionCompute, QuestionFreeText, QuestionMultipleChoice, Survey
from edsl.sharedstate import SharedState, SharedStateMap, balanced_allocator, current
from edsl.sharedstate.balanced_allocation import allocation_answer_template

stores = ["East", "West"]
codes = ["0", "1"]
def reserve(store):
    state = SharedState(poster=balanced_allocator(codes))
    draw = SharedStateMap(state).by("poster-study-" + store).poster
    return [
        draw.allocate(respondent_id=current.agent.respondent_id),
        draw.read(),
        QuestionCompute(question_name=store.lower(), result_type="text",
                        question_text=allocation_answer_template("poster", 1)),
    ]

picture = "![]({{ [scenario.e0, scenario.e1, scenario.w0, scenario.w1][slot.answer | int] }})"
survey = Survey([
    QuestionMultipleChoice(question_name="store", question_text="Which store did you visit?",
                           question_options=stores),
    *reserve("East"), *reserve("West"),
    QuestionCompute(question_name="slot", result_type="text",
                    question_text="{{ east.answer if store.answer == 'East' else 2 + (west.answer | int) }}"),
    QuestionMultipleChoice(question_name="rating", question_text=picture + " Is it clear?",
                           question_options=["Yes", "No"]),
    QuestionFreeText(question_name="reason", question_text=picture + " Why?"),
])
for store in stores:
    name = store.lower()
    survey.add_skip_rule(name, "{{ store.answer }} != " + repr(store))
    survey.add_stop_rule(name, "{{ " + name + ".answer }} not in " + repr(codes))
survey.git.save("posters.ep", sync_coop=False)
```

Run `ep surveys show posters.ep`. Check for two state IDs and a skip rule
on each draw. Keep the store question required. For optional or ineligible
responses, skip both reservations and all poster questions.

## Verify every possible poster after reload

This offline test uses filenames as stand-ins for the four assets. For
Humanize, attach the four real files as FileStore values in **one** scenario
row and preview each path. Separate scenario rows would introduce a second
source of variation.

```python
from edsl import Survey

saved = Survey.git.load("posters.ep", sync_coop=False)
assets = {key: key + ".png" for key in ("e0", "e1", "w0", "w1")}
for store, offset in [("East", 0), ("West", 2)]:
    for code in ("0", "1"):
        context = {"scenario": assets, "store": {"answer": store},
                   store.lower(): {"answer": code}}
        context["slot"] = saved["slot"].answer_question_directly(context)
        assert context["slot"]["answer"] == str(offset + int(code))
        expected = "![](" + assets[store[0].lower() + code] + ")"
        for question in ("rating", "reason"):
            assert saved[question].render(context).question_text.startswith(expected)
```

Also [rehearse alternating store visits](stratified-randomizers.md).
Count reservations within each store and check the displayed poster against
the saved code. Reservations advance before a shopper completes the survey.
