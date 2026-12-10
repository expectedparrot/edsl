# Allocate a training fund and retain unmet demand

A learning team has a fixed dollar budget. Employees request one course at a published price. A request that fits the remaining fund is committed immediately. An unaffordable request goes on the waitlist; later, cheaper requests can still fit. The team can see what it funded and which courses it turned away.

```python
from edsl.examples.shared_state.live_status.training_budget import build_survey

survey, states = build_survey(budget=550)
survey.save("training-budget.ep")
```

The course question shows the balance from its initial read. The machine checks the current balance again at the `request` write. It stores one course and one funding decision per respondent ID. The spend and dashboard totals are derived from those stored decisions. A read after the write supplies the receipt. Replaying a request keeps the original decision, and a changed request under the same ID cannot spend the money again.

Try three separate requests in order: **Project planning** ($350), **Data visualization** ($500), and **Spreadsheet modeling** ($200). The first and third are funded. The second stays on the waitlist. The dashboard should show $550 committed, zero remaining, and one waitlisted data-visualization request.

Edit `COURSES` to change the offered classes and their whole-dollar prices. The example makes commitments for one funding round. It does not charge employees, register them with course vendors, or promote waitlisted requests automatically.
