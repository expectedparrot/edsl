# Follow a timer through shuffled page slots

A survey has two pages. Keep the introduction first and randomly distribute
two prompts and a passive timer across the remaining three slots. A timer
that lands on the second page measures that page only.

A blank, always skipped message reserves the timer's place in the draw.
For Humanize, name its original group in `page.group` and the message in
`slot_question`. Coopr looks up its actual page in the saved order. A hidden
marker never displays an extra prompt. Timing applies only to human visits.

## Create the survey and Humanize settings

```python
import json
from pathlib import Path
from edsl import QuestionFreeText, Survey, SurveyMessage

survey = Survey([
    SurveyMessage(question_name="intro", question_text="Think about your last trip."),
    SurveyMessage(question_name="clock_slot", question_text=""),
    QuestionFreeText(question_name="route", question_text="Which route did you take?"),
    QuestionFreeText(question_name="cost", question_text="What did your trip cost?"),
])
survey.add_question_group("intro", "clock_slot", "opening")
survey.add_question_group("route", "cost", "closing")
survey.add_skip_rule("clock_slot", "True")
survey.randomize_question_order(
    "travel", ["clock_slot", "route", "cost"], fixed_page_slots=True,
)
schema = {"survey": {"presentation": "group", "page_timers": [{
    "key": "trip", "page": {"group": "opening"}, "slot_question": "clock_slot",
    "metrics": ["page_submit", "click_count"],
}]}}
survey.git.save("travel.ep", sync_coop=False)
Path("travel.json").write_text(json.dumps(schema))
```

## Verify every permutation

```python
import json
from pathlib import Path
from edsl import Survey
from edsl.coop.coop_humanize_schema import validate_humanize_schema

saved = Survey.git.load("travel.ep", sync_coop=False)
settings = json.loads(Path("travel.json").read_text())
validate_humanize_schema(saved, settings)
timer, = settings["survey"]["page_timers"]
marker = timer["slot_question"]
assert saved.rule_collection.skip_question_before_running(saved.question_names.index(marker), {})
draws = {}
for seed in range(100):
    order = saved.draw_question_plan(order_seed=seed)["order"]
    index = saved.question_page_indices(order)[marker]
    group, = [name for name, (a, b) in saved.question_groups.items() if a <= index <= b]
    assert group == ("opening" if order[1] == marker else "closing")
    draws[tuple(order)] = group
assert len(draws) == 6
assert list(draws.values()).count("opening") == 2
```

Leave every potential destination free of other timers and question time
limits. A timer that moves this way cannot enforce a deadline, show a clock,
or provide an input to routing. To measure a fixed page regardless of the
draw, omit `slot_question` and skip the placeholder entirely.
