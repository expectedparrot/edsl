# Shuffle cards then rank them within named groups

A transit agency asks riders to sort three improvements into “Now” and
“Later” and rank each group. Show the cards in random order. Ask why a
rider would prioritize shelters only if they placed Shelters in Now.

Use `QuestionGroupRank` for Pick, Group, & Rank. Shuffle the starting
pool with `questions_to_randomize`. The order inside each submitted list
is the rider's ranking. Choose unique labels and use those same labels
in the rule, even if Humanize adds bold text or color.

```python
from edsl import Survey, QuestionFreeText, QuestionGroupRank
from edsl.surveys.rules import group_rank_condition

cards = QuestionGroupRank(
    question_name="priorities",
    question_text="Group the projects and rank each group from highest to lowest.",
    question_options=["Shelters", "Lighting", "Signs"],
    group_labels=["Now", "Later"],
    min_items=3, max_items=3, min_per_group=1,
)
why = QuestionFreeText(question_name="reason", question_text="Why prioritize shelters?")
study = Survey([cards, why], questions_to_randomize=["priorities"])
study.add_question_group("priorities", "priorities", "sorting")
study.add_question_group("reason", "reason", "followup")
study.add_skip_rule("reason", group_rank_condition(cards, "Shelters", "Now", selected=False))
study.git.save("projects.ep", sync_coop=False)
```

Reopen the package. Check both ranks in Now and a placement in Later.
For an optional task, decide how to route a skipped page separately.
Neither membership test matches a missing answer.

```python
from edsl import Survey

study = Survey.git.load("projects.ep", sync_coop=False)
assert "priorities" in study.questions_to_randomize
for _ in range(5):
    view = study.draw()
    assert sorted(view["priorities"].question_options) == ["Lighting", "Shelters", "Signs"]
    for now, later, ask in [
        (["Shelters", "Signs"], ["Lighting"], True),
        (["Signs", "Shelters"], ["Lighting"], True),
        (["Lighting"], ["Shelters", "Signs"], False),
    ]:
        answer = {"Now": now, "Later": later}
        view["priorities"].create_response_model()(answer=answer)
        page = view.next_group("sorting", {"priorities": answer})
        assert page["question_names"] == ["reason"] if ask else page["is_end"]
```

If the entire task allows just one card, set `min_items=1, max_items=1` and
leave the per-group minimum at zero. Pipe the selected label on the next
page with `{{ priorities.answer | single_ranked_choice | verbatim }}`.
One card per group can yield several labels and needs a different prompt.
