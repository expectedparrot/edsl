# Reserve shared equipment without double-booking

A repair café has one soldering iron, one rivet press, and one torque wrench. A borrower holds a tool while deciding whether to confirm the reservation. The next borrower should see what can still be reserved, even if two people opened the survey together.

```python
from edsl.examples.shared_state.live_status.tool_library import build_survey

survey, states = build_survey()
survey.save("equipment.ep")
```

The initial read supplies the available tools. Selecting a tool calls `hold` with the respondent ID as both owner and reservation token. Capacity is checked at the write. The following read checks whether the hold succeeded. If someone took the tool in the meantime, the survey offers one remaining alternative when possible. Only a respondent with an actual hold reaches **Confirm** or **Release**. The dashboard projects inventory status and a count of available tools.

Rehearse with two attempts open on the tool selector. Both choose the soldering iron. One gets the hold; the other can choose a different tool. Release the winning hold and start a third attempt. The soldering iron should be available again. Confirming it instead removes it from subsequent choices.

Replace the inventory in the builder to model individual devices or rooms. Each label is one reservable unit. An abandoned hold persists; a desk that promises automatic expiry needs a release policy and a trusted clock.
