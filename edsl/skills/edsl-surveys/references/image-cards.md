# Shuffle picture cards and follow up on the top ranked image

A designer wants people to rank two pictures. Randomize the starting order.
Ask what stood out about the first design only when the respondent ranked
it first. Allow either picture to be left out, but require at least one.

Use two local files named `a.png` and `b.png`. Keep both files in one
scenario so that one respondent sees the whole deck. Give each card a
stable key, even when two cards share a file. Use neutral keys and filenames
because model prompts and accessible controls can include them.
`show_label=False` hides the printed key in Humanize.

```python
from edsl import FileStore, QuestionFreeText, QuestionGroupRank, Scenario, ScenarioList, Survey
from edsl.surveys.rules import group_rank_condition

pictures = ScenarioList([Scenario({"pic_a": FileStore("a.png"), "pic_b": FileStore("b.png")})])
cards = QuestionGroupRank(
    question_name="designs",
    question_text="Rank one or both pictures, favorite first.",
    question_options=["A", "B"],
    choice_images={
        "A": {"field": "pic_a", "show_label": False},
        "B": {"field": "pic_b", "show_label": False},
    },
    group_labels=["Favorites"], min_items=1, max_items=2,
)
why = QuestionFreeText(question_name="reason", question_text="What stood out about your first choice?")
study = Survey([cards, why], questions_to_randomize=["designs"])
study.add_question_group("designs", "designs", "ranking")
study.add_question_group("reason", "reason", "followup")
first = group_rank_condition(cards, "A", "Favorites", rank=1)
study.add_skip_rule("reason", f"not ({first})")
study.git.save("pictures.ep", sync_coop=False)
pictures.git.save("files.ep", sync_coop=False)
```

Reopen both packages. Check first place, second place and omission after
each shuffle. For membership at any position, omit `rank`.

```python
from edsl import ScenarioList, Survey

study = Survey.git.load("pictures.ep", sync_coop=False)
pictures = ScenarioList.git.load("files.ep", sync_coop=False)
assert "designs" in study.questions_to_randomize
for _ in range(5):
    view = study.draw()
    for key in view["designs"].question_options:
        field = view["designs"].choice_images[key]["field"]
        assert field == "pic_" + key.lower()
        assert pictures[0][field].base64_string
    for order in (["A", "B"], ["B", "A"], ["B"]):
        answer = {"Favorites": order}
        view["designs"].create_response_model()(answer=answer)
        page = view.next_group("ranking", {"designs": answer})
        if order[0] == "A":
            assert page["question_names"] == ["reason"]
        else:
            assert page["is_end"]
job = study.by(pictures)
```

For a human preview, use the job with `scenario_list_method="single_scenario"`
when calling `humanize`. Check that moving a card moves the corresponding
picture and that changing first place changes the follow-up. A model needs
image inputs. Inspect the attached files before running a paid job.

## Repeat a picture or display it in the instructions

For a deck with six copies of each picture, replace the two option keys
with twelve distinct keys. Bind the first six to `pic_a` and the others
to `pic_b`. Require three placements with `min_items=3, max_items=3`.
To ask about picture A in first place, combine the six first-place
conditions with `or`. A later copy in the ranking must not trigger the rule.

To show a sample before the task, include `![]({{ scenario.pic_a }})` in the
question text. For a styled Humanize prompt, put
`{"tag":"img","field":"pic_a","width":60,"height":30,"alt":"Sample"}`
at the same position in `prompt_content`. The field must correspond to a
file referenced in the text. Set the card's own `width`, `height` and
`alt` in its `choice_images` entry. Check the sample and the cards at
their respective sizes.

For a QSF with an inline image, supply the local original with
`ep surveys import-qsf study.qsf --graphic 'https://example.org/picture.png' picture.png --output study.ep`.
The URL is an exact lookup key. The command never fetches it.
