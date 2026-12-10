---
name: edsl-humanize-shared-state
description: Use EDSL shared state with Humanize when human respondents share quotas, assignments, reservations, or tallies. Attach a machine to a survey, deploy it on Coopr, monitor its state, and optionally publish live results.
---

# Shared state with Humanize

Use a shared-state machine when one person's survey activity should affect another person's experience. A museum can balance two exhibit labels as visitors arrive. A tool library can remove a reserved tool from the next borrower's choices. Both run as ordinary human surveys.

## Ten research and business surveys

Each guide identifies what one submission changes, what the next respondent sees, and an outcome to check. All ten have an importable survey builder and a live projection.

| Application | What shared state coordinates |
| --- | --- |
| [Recruitment quotas](references/gender-quota.md) | Admit five women and five men, including the last eligible respondent. |
| [Exhibit label experiment](references/exhibit-labels.md) | Balance exposures across two texts and measure comprehension among respondents who answer. |
| [Shipping service comparisons](references/product-comparisons.md) | Assign product pairs adaptively and stop at a comparison budget. |
| [Purchase reason discovery](references/purchase-reasons.md) | Promote write-ins to later choices and stop after a run of familiar reasons. |
| [Shipment service forecast](references/shipment-forecast.md) | Pool probability distributions and show disagreement about next week’s service level. |
| [Neighborhood investment priorities](references/neighborhood-priorities.md) | Combine complete rankings and show mean positions as ballots arrive. |
| [Equipment reservations](references/equipment-reservations.md) | Hold, confirm, or release individual tools across concurrent borrowers. |
| [Meeting availability](references/meeting-poll.md) | Paint a day-by-time grid and identify the slots that work for the group. |
| [Training budget](references/training-budget.md) | Fund requests within a dollar cap and count unmet demand by course. |
| [Invoice discrepancy review](references/invoice-review.md) | Obtain two independent matches or route a flagged invoice for investigation. |

Save the package using the selected guide. To validate and then publish, substitute its filename and your chosen slug below. The meeting poll also supplies a Humanize layout; pass its schema as shown in that guide.

```sh
ep validate --file equipment.ep
ep humanize create --survey equipment.ep --live-results-slug repair-cafe-equipment
```

The second command returns `data.live_results_url`. For private fieldwork, omit the slug and leave publication off. From an EDSL source checkout, `python -m pytest -q tests/sharedstate/test_research_business_surveys.py` rehearses all ten with saved surveys and scripted respondents.

To read the version-matched implementation after importing a builder, run
`import inspect; print(inspect.getsource(inspect.getmodule(build_survey)))` in
Python. The equipment, pairwise, and reason-discovery builders import their
transition rules from `edsl.examples.shared_state.machine_primitives`. The
shipment survey uses the shared distribution builder in `live_status.firefly`.

## Attach the machine and deploy the survey

The museum survey uses `states.by("study").board` so visitors in the same deployment share one set of counts. Before showing the quiz, `board.allocate(...)` assigns the less-shown label to the visitor, and `board.read()` makes the assigned text available to the question as `{{ shared_state.board.label }}`. After the visitor answers, `board.answer(..., choice=quiz.answer)` records the outcome for that label. A visitor who leaves at the quiz contributes a start but no answer.

```python
from edsl.examples.shared_state.live_status.museum import build_survey

survey, states = build_survey()
survey.save("museum.ep")
```

```sh
ep validate --file museum.ep
ep humanize create --survey museum.ep --name "Museum label study"
```

In Python, deploy the same survey with `survey.humanize(human_survey_name="Museum label study")`. Coopr persists the machine state in the deployment's database as respondents reach the attached steps. A second deployment starts with its own state. For authoring commands, answer bindings, and scope keys, see `edsl:edsl-shared-state`.

Use question-by-question presentation for these surveys. The human runner supports synchronous state steps and rejects interview and worker-run questions in a shared-state survey. If you change the published machine or its bindings, create a new deployment.

## Check how respondents interact

Use the respondent URL on a test deployment for a multi-person rehearsal. Open the museum survey as two distinct anonymous attempts. The first visitor sees the Technical label and the second sees Story. Reopening the first attempt preserves its assignment. Preview attempts have isolated state.

Open the deployment's **Shared state** tab in Coopr to inspect the map, current state by scope, and any declared dashboard tables. In the museum example, open both attempts and answer only one. Expect one start per label and one answer in total.

## Optionally share a public view

If respondents or outside observers should see the state, declare a `dashboard_table` on a fixed scope and enable the public page. See [publishing live results](references/publishing-live-results.md) for the slug, visibility, and thank-you link. See [average ranks and pooled forecasts](references/ranks-and-forecasts.md) for two worked views and a local calculation check.
