# Shuffle rows in a fixed budget

Ask each participant to divide 100 points among parks, libraries and
buses. Randomize the order of the three rows. Store each amount under a
stable key so a later analysis can compare allocations across orders.

## Build with the CLI

Run in an empty directory. Supply short keys as options and the displayed
wording as labels. Use the option shuffle on the budget question itself.

```sh
ep surveys create --question-type budget --question-name spend --question-text "Allocate 100 points to city services." --budget-sum 100 --option park --option library --option bus --option-label "park=Public parks" --option-label "library=Libraries" --option-label "bus=Bus routes" --output services.ep
ep surveys set-option-randomization services.ep --question spend
ep surveys show services.ep
```

## Check every order

An interview supplies amounts in the order shown. Reopen the survey and
check that the same underlying allocation survives every order. A response
below the total must fail even after a shuffle.

```python
from itertools import permutations
from edsl import Survey
from edsl.questions.exceptions import QuestionAnswerValidationError

survey = Survey.git.load("services.ep", sync_coop=False)
assert survey.questions_to_randomize == ["spend"]
expected = {"park": 10, "library": 60, "bus": 30}
labels = {"park": "Public parks", "library": "Libraries", "bus": "Bus routes"}
seen = set()
for seed in range(100):
    item = survey["spend"].draw(random_seed=seed)
    order = item.question_options
    seen.add(tuple(order))
    assert item.option_labels == labels
    model = item.create_response_model()
    amounts = model(answer=[expected[key] for key in order]).answer
    stored = item._translate_answer_code_to_answer(amounts, {})
    assert stored == [{key: expected[key]} for key in order]
    try:
        model(answer=[10, 60, 29])
    except QuestionAnswerValidationError:
        pass
    else:
        raise AssertionError("Accepted a total of 99")
assert seen == set(permutations(expected))
```

For a Qualtrics import, inspect `data.choice_keys` for the original choice
ID of each option. A full row shuffle preserves every option and the
required total. A sample can change the set of possible allocations and
requires separate review. For labels supplied by earlier responses,
see [budget labels](budget-labels.md).
