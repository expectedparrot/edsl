# Route by US region or metro area

To ask a follow-up only inside a selected area, add a Boolean scenario
field to the Humanize survey settings. Here the area includes Oregon and
the Washington, D.C. metro area. Keep the code as text.

```python
from edsl import QuestionFreeText, Scenario, ScenarioList, Survey
from edsl.coop.location_map import LocationMap

area = LocationMap(field="in_area", country="US", regions=["OR"], metro_codes=["511"])
settings = {"survey": {"location_maps": [area.model_dump()]}}
survey = Survey([
    QuestionFreeText(question_name="local", question_text="Which local transit line do you use?"),
    QuestionFreeText(question_name="travel", question_text="How often do you travel?"),
])
survey.add_skip_rule("local", "'{{ scenario.in_area is true }}' != 'True'")
cases = ScenarioList([
    Scenario(in_area=area.matches("US", "OR")),
    Scenario(in_area=area.matches("US", "DC", "511")),
    Scenario(in_area=area.matches("FR")),
])
job = survey.by(cases)
```

Expect both questions for the first two rows and only travel for the
third. For an imported QSF, keep the generated rules and the complete
Humanize schema. Use the exact field name in the CLI receipt.

The browser deployment needs a trusted country, region and metro
provider. Coopr checks membership once before drawing the interview,
stores the decision and reuses it on refresh. An absent observation can
still be decisive if another area matches or the country is outside the
US. An indeterminate live attempt requires a working provider. An
unconfigured preview has unknown membership and satisfies neither
comparison. Use these approximate inputs for routing only.
