# Pool forecasts for next week’s delivery service level

Ask planners and dispatchers what fraction of the orders promised for next week will arrive by their promised date. Each forecaster distributes a unit of probability over ten intervals from zero to one. This captures disagreement about the operating outcome even when two forecasters report similar point estimates.

```python
from edsl.examples.shared_state.live_status.shipment_forecast import build_survey

survey, states = build_survey()
survey.save("shipment-forecast.ep")
```

The question supplies the same three historical service levels to everyone. The write validates one bounded mass for every bin and a total of one within the question’s tolerance. The machine appends the accepted vector to the study-wide forecasts. Its dashboard projects the interval edges, each individual mass, and the equally weighted mean mass. Coopr draws a light line for each submission and a heavy line for their average. The public chart reveals individual distributions without names.

For a reproducible calculation, put all mass in the first bin in one attempt and all mass in the last bin in another. Each endpoint of the average now has probability 0.5 and the other eight bins have zero. **Draw from the average** should sample one of those two bins. A fresh independent submission receives a full ballot weight; use the deployment’s respondent access settings when the protocol calls for one submission per forecaster.

For a field study, set the target week, denominator, and historical observations in the prompt before deployment. Use another deployment for a new forecasting round so the weeks’ distributions stay separate.
