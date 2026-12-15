# Shuffle only the matrix rows with names entered earlier

Ask for two optional names. On the following page, rate each person the
respondent named. Shuffle the eligible rows. If both names are empty, skip
the grid. Give each entry its own key so two people called Lee can receive
different ratings. Keep the names in `item_labels` and use `verbatim` for
respondent text.

Save in an empty directory.

```python
from edsl import QuestionFreeText, QuestionMatrix, Survey

names = [QuestionFreeText(question_name=k, question_text=text) for k, text in
         [("first", "Name a colleague."), ("second", "Name another colleague.")]]
grid = QuestionMatrix(
    question_name="ratings", question_text="How often do you meet?",
    question_items="""{{ ['a' if first is defined and first.answer else none,
                          'b' if second is defined and second.answer else none]
                         | reject('none') | list }}""",
    item_labels={
        "a": "{{ first.answer | verbatim if first is defined and first.answer else '' }}",
        "b": "{{ second.answer | verbatim if second is defined and second.answer else '' }}",
    },
    question_options=["Weekly", "Monthly"], randomize_items=True,
)
study = Survey([*names, grid])
study.add_question_group("first", "second", "people")
study.add_question_group("ratings", "ratings", "frequency")
study.add_skip_rule("ratings", "not ({{ first.answer if first and first.answer else 0 }} or {{ second.answer if second and second.answer else 0 }})")
study.git.save("people.ep", sync_coop=False)
```

Reopen and test all three paths. Keep the two name questions optional in
Humanize. A required grid needs a rating for every visible row. To permit
partial submissions in EDSL, set `allow_partial=True` on the matrix.

```python
from edsl import Survey
from edsl.runner.question_resolution import resolve_question_data

study = Survey.git.load("people.ep", sync_coop=False)
grid = study["ratings"]
assert study.next_group("people", {"first": "", "second": ""})["is_end"]
for answers, keys in [
    ({"first": "", "second": "Lee"}, {"b"}),
    ({"first": "Lee", "second": "Lee"}, {"a", "b"}),
]:
    assert study.next_group("people", answers)["question_names"] == ["ratings"]
    rendered = grid.render({k: {"answer": v} for k, v in answers.items()})
    assert rendered.item_labels == {key: "Lee" for key in keys}
    orders = set()
    for seed in range(12):
        view = resolve_question_data(grid.to_dict(), answers, {}, item_randomization_seed=seed)
        assert set(view["item_labels"]) == keys
        orders.add(tuple(view["question_items"]))
    assert orders == ({("b",)} if len(keys) == 1 else {("a", "b"), ("b", "a")})
```

## Use the names as checkbox columns

For a brief asking which colleagues helped with each task, put this
grid after the name page. Keep the names separate even if both are Lee.
An empty name hides its column. Two fixed answers are always available.
Each can be chosen only on its own within a row.

```python
from edsl import QuestionCheckboxMatrix

tasks = QuestionCheckboxMatrix(
    question_name="tasks", question_text="Who helped you?",
    question_items=["Design", "Review"],
    question_options="""{{ ['a' if first is defined and first.answer else none,
                          'b' if second is defined and second.answer else none,
                          'neither', 'unsure'] | reject('none') | list }}""",
    column_labels={
        "a": "{{ first.answer | verbatim if first is defined and first.answer else '' }}",
        "b": "{{ second.answer | verbatim if second is defined and second.answer else '' }}",
        "neither": "Neither", "unsure": "Not sure",
    },
    exclusive_options=["neither", "unsure"], min_selections=1,
)
both = tasks.render({"first": {"answer": "Lee"}, "second": {"answer": "Lee"}})
assert both.column_labels["a"] == both.column_labels["b"] == "Lee"
assert tasks.render({"second": {"answer": "Lee"}}).question_options == ["b", "neither", "unsure"]
assert tasks.render({}).question_options == ["neither", "unsure"]
```
