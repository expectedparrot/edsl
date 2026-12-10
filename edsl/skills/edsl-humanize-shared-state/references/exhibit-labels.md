# Compare two exhibit labels and measure comprehension

A museum is deciding how to explain cyanotypes. Each visitor sees either a technical description or a story about placing a fern on photographic paper. Both lead to the same comprehension question. The comparison needs two denominators: visitors shown each label, and visitors who answered.

```python
from edsl.examples.shared_state.live_status.museum import build_survey

survey, states = build_survey()
survey.save("exhibit-labels.ep")
```

`board.allocate(person=...)` runs **before** the quiz. In one transition it binds a new respondent ID to the less-shown arm and increments that arm’s starts. A tie goes to Technical. A read then supplies that person’s label to the quiz text. The write after the quiz accepts one choice from an assigned visitor and updates the arm’s answered and correct counts. The dashboard reports percent correct among answered quizzes. An arm with no answers has an empty rate.

Open two attempts on a fresh deployment. Leave the first at the Technical quiz. In the second, answer the Story quiz correctly with **It stays pale**. Both labels have one start. Only Story has an answer and a rate of 100%. Finishing the first attempt changes Technical’s outcome while preserving its original assignment.

For a different exhibit, edit the two passages and the common quiz together. The first member of `ANSWERS` is the scoring key. The example uses predictable, balanced allocation. A study requiring randomized assignment needs a randomized allocation rule.
