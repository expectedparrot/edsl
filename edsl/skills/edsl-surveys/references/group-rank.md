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

## Start with placed cards and allow a new suggestion

For a request to seed two lists, shuffle the remaining projects and ask
for details on a new suggestion, use the card label as its stable key.

```python
from edsl import QuestionGroupRank, Survey
from edsl.surveys.rules import group_rank_condition

projects = QuestionGroupRank(
    "projects", "Move projects between lists and order each list.",
    ["Trees", "Lighting", "Shelters", "Signs", "New suggestion"],
    ["Now", "Later"],
    initial_groups={"Now": ["Trees"], "Later": ["Signs"]},
    write_in_options={"New suggestion": "required"},
)
view = Survey([projects], questions_to_randomize=["projects"]).draw()
assert view["projects"].initial_groups == projects.initial_groups
answer = {"Now": ["New suggestion: Play area", "Trees"], "Later": ["Signs"]}
view["projects"].create_response_model()(answer=answer)
first = group_rank_condition(projects, "New suggestion", "Now", rank=1)
```

Use `first` in a skip rule to hide a later question when that card is
first. The text is required only while the card is assigned. Use
`"optional"` to accept the bare label too. In a single group, pipe
`{{ projects.answer | ranked_selection(["New suggestion"], true, true) | verbatim }}`
to display the details in rank order. Set the last flag to `false` for
labels only. For multiple groups as above, test placements separately.

## Check comprehension with one card per group

For “match each color to the correct category before continuing”, use

```python
from edsl import QuestionGroupRank, Survey

colors = QuestionGroupRank(
    "colors", "Match each color", ["Blue", "Red"], ["Warm", "Cool"],
    required_matches={"Warm": "Red", "Cool": "Blue"},
)
survey = Survey([colors], questions_to_randomize=["colors"])
```

Require the answer `{"Warm": ["Red"], "Cool": ["Blue"]}`. Try swapping the two
cards after a shuffle. Both the browser and server should reject the swap.
Start with an empty board and fixed labels. The key is visible to the browser,
so avoid this design for confidential grading. After QSF import, inspect
`data.required_matches` and any `data.archived_required_matches`. A library
message ID is retained for review and Coopr supplies generic retry wording.

## Numeric Qualtrics exports

Check group codes separately for each task, even within a single file. The
default starts at zero. For a verified one-based group column, use the same
base in both directions. Ranks always start at one.

```python
mapping = report.group_ranks["cards"]
answer = mapping.decode(groups, ranks, group_base=1)
assert mapping.encode(answer, group_base=1) == (groups, ranks)
```

Key both dictionaries by source choice ID. Use `encode_with_text` for
write-ins. Keep repeated images as distinct cards. Answer ranks alone cannot
recover the order of the original pool.
