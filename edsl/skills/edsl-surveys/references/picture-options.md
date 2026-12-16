# Sample picture options and ask why one image was chosen

Show two of three product photos in random order. Ask for a reason only
when the shopper chooses photo B. Everyone sees a final question.

Put three local originals called `a.png`, `b.png` and `c.png` in a new
directory. Keep them in one scenario. Use neutral file and answer names
because a model can see both. Give each answer a permanent key even when
two options use the same file or caption.

```python
from edsl import FileStore, QuestionFreeText, QuestionMultipleChoice, Scenario, ScenarioList, Survey

files = ScenarioList([Scenario({k: FileStore(k + ".png") for k in "abc"})])
pick = QuestionMultipleChoice(
    "pick", "Which design do you prefer?", ["A", "B", "C"],
    option_sample_size=2,
    option_content={
        k.upper(): [{"field": k, "alt": "Design " + k.upper(), "width": 160}]
        for k in "abc"
    },
)
survey = Survey([
    pick,
    QuestionFreeText("why", "What stood out about that design?"),
    QuestionFreeText("finish", "Anything else?"),
])
survey.add_skip_rule("why", "{{ pick.answer }} != 'B'")
survey.git.save("pictures.ep", sync_coop=False)
files.git.save("photos.ep", sync_coop=False)
```

Run `ep surveys show pictures.ep`. Look for the full pool, the draw size
and the image fields in `data.questions[0]`. Reopen both files. Test all
three routes, then have a local model select the first picture. Only the
two displayed files should reach the model.

```python
from edsl import Model, ScenarioList, Survey

survey = Survey.git.load("pictures.ep", sync_coop=False)
files = ScenarioList.git.load("photos.ep", sync_coop=False)
for key in survey["pick"].question_options:
    target = survey.next_question("pick", {"pick.answer": key})
    assert target.question_name == ("why" if key == "B" else "finish")

def reply(user_prompt, system_prompt, files_list):
    if "Which design" not in user_prompt:
        return "Good"
    shown = [k for k in "abc" if "<see file " + k + ">" in user_prompt]
    assert len(shown) == len(files_list) == 2
    return min(shown, key=lambda k: user_prompt.index("<see file " + k + ">")).upper()

job = survey.by(files)
results = job.by(Model("test", func=reply)).run(
    disable_remote_inference=True, disable_remote_cache=True, cache=False,
    progress_bar=False, stop_on_exceptions=True,
)
row, = results
first, second = row["randomization"]["option_orders"]["pick"]
assert first != second and row.answer["pick"] == first
assert (row.answer.get("why") == "Good") == (first == "B")
```

For a full shuffle, omit `option_sample_size` and pass
`questions_to_randomize=["pick"]` to `Survey`. For multiple selections,
use `QuestionCheckBox` with the same content map and a full shuffle.
A caption can precede or follow a file. For example, use
`["Try ", {"field": "a"}, " today"]`. A balanced allocation can supply
the displayed keys from a prior answer. Keep a single draw and rehearse
each possible assignment.

For Humanize, attach the saved scenario list with
`scenario_list_method="single_scenario"`. Use radio buttons or checkboxes.
Verify the same images and order after a refresh, then select each image
and inspect the submitted key. A dropdown cannot display these pictures.

### Show a participant's bid with a picture

Ask for a number on an earlier page. Keep the currency sign in a literal
part. Use the scenario files from the first example.

```python
from edsl import QuestionMultipleChoice, QuestionNumerical, Survey

offer = QuestionMultipleChoice(
    "offer", "Which would you take?", ["ticket", "cash"],
    option_content={
        "ticket": [{"field": "a"}, " $", {"numeric_answer": "bid"}],
        "cash": ["$5"],
    },
)
auction = Survey([QuestionNumerical("bid", "Your bid?", min_value=0), offer],
                 questions_to_randomize=["offer"])
for bid in (0, 5, 6.25):
    shown = auction["offer"].render({"bid": {"answer": bid}})
    assert shown.option_content["ticket"][-1] == str(bid)
    assert shown.option_content["cash"] == ["$5"]
```

Check the tie at five dollars. Branch on `ticket` or `cash`. In a human
preview, edit the bid and revisit the offer to check that the new price
appears beside the same image. A skipped bid leaves the amount blank.
