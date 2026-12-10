# Average ranks and pooled distributions

## Publish a forecast chart

This packaged example uses a `QuestionDistribution` over ten intervals on [0, 1]. The survey attaches a write after the question. Each accepted forecast adds one probability vector to the shared machine. Its dashboard emits one row per bin with exactly the column keys `left`, `right`, `individuals`, and `mean`. Coopr draws a light curve per forecast and a heavy curve for the equally weighted mean. **Draw from the average** samples a bin using its mean mass, then draws uniformly within it in the browser.

```python
from edsl.examples.shared_state.live_status.firefly import build_survey

survey, states = build_survey()
survey.save("forecast.ep")
```

To see the full machine definition for either example, use `import inspect` and `print(inspect.getsource(build_survey))` after importing its builder. In the forecast builder, follow `board.submit(forecast=question.answer)` from the survey into the machine's `submit` command, then read the `status` view to see how the stored forecasts become chart rows.

Check the empty chart and two known responses in the same Python session.

```python
from edsl.sharedstate.dsl_runtime import default_runtime

runtime = default_runtime()
machine = states.definition.machines["board"]
state = runtime.initial_state(machine)
table = runtime.render_view(machine, state)["status"]
assert table["metrics"]["Forecasts"] == 0

keys = survey.questions[0].answer_keys
for endpoint in (keys[0], keys[-1]):
    forecast = {key: float(key == endpoint) for key in keys}
    state = runtime.execute(machine, state, "submit", {"forecast": forecast}).state

table = runtime.render_view(machine, state)["status"]
assert table["metrics"]["Forecasts"] == 2
assert [row["mean"] for row in table["rows"]] == [0.5] + [0.0] * 8 + [0.5]
```

## Publish an average-rank table

For a ranked ballot, use the neighborhood priorities example. Each voter ranks all four options. The machine increments one sum per option and a ballot count. The public view divides each sum by the count. Rank 1 means first place. Before the first ballot the means are empty. Equal scores are listed alphabetically.

```python
from edsl.examples.shared_state.average_ranks import build_survey

survey, states = build_survey(state_id="neighborhood-priorities")
survey.save("priorities.ep")
```

```sh
ep humanize create --survey priorities.ep --live-results-slug neighborhood-priorities
```

For a quick rehearsal on a test deployment, submit one ranking and its exact reverse from two separate attempts. The page should show two ballots and a mean rank of 2.5 for every option.
