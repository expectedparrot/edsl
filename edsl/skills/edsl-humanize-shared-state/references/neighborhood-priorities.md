# Rank neighborhood investment priorities

Ask residents to rank safer crossings, street trees, protected bike lanes, and bus shelters. A shared leaderboard lets the planning team compare the four investments as ballots arrive. Everyone ranks the same four alternatives, so each mean uses the same denominator.

```python
from edsl.examples.shared_state.average_ranks import build_survey

survey, states = build_survey(state_id="neighborhood-priorities")
survey.save("priorities.ep")
```

The `QuestionRank` requires a complete ordering. The machine’s `vote` command also validates that the ballot contains every option once. It folds the ordering into four position totals, using one for first place, and increments the ballot count. The `leaderboard` view divides each total by the count and sorts the means from lowest to highest. Before the first ballot the means are empty. A tie keeps both scores and displays the labels alphabetically.

To rehearse, submit the listed order from one attempt. Expect ranks 1, 2, 3, and 4. Submit its exact reverse from a second attempt. All four should now average 2.5. That tie can arise from strongly opposed ballots, so the table alone cannot establish consensus. The shared machine stores totals; the survey Results retain individual ballot orderings for later analysis.

Set the options before fielding. Changing the choice set calls for a separate survey so the reported positions remain comparable across ballots.
