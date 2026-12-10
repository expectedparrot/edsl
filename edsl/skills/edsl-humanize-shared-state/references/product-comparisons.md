# Prioritize shipping services with adaptive pairwise comparisons

A product team wants to compare pickup lockers, weekend delivery, live tracking, and a two-hour delivery window. Asking each shopper to choose between two services keeps the interview short. Earlier answers determine which pairs later shoppers see.

```python
from edsl.examples.shared_state.live_status.product_comparisons import build_survey

survey, states = build_survey(budget=24)
survey.save("shipping-services.ep")
```

The survey binds the portable comparisons machine to one fixed study. Its before-question `assign` command records two options and their seeded display order under the respondent ID. The read supplies exactly those options to the preference question. `compare` accepts a winner from that pair, updates both ratings and the pair’s observation count, and consumes one unit of budget. Reopening an assignment preserves the pair. New arrivals stop at the gate after the accepted-answer budget is spent. Concurrent open assignments may outnumber the remaining answers.

The machine initially favors under-observed pairs. After coverage it favors close scores and periodically explores. The live table lists services by their current preference scores and shows comparisons counted against the target. A score describes relative preference under this update rule; it has no percentage unit.

For a short rehearsal pass `budget=2`. Submit the first displayed option from each of two attempts. The live table should count two comparisons, and a third attempt should finish without a preference question. Supply your own distinct service labels through `items`. For independent judgments, keep the results link with the research team until respondents finish.
