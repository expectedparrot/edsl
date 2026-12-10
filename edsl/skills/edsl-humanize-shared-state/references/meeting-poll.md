# A meeting poll with a paintable grid and live progress

The organizer proposes days and times. Each respondent enters a display name, sees earlier ballots, then marks their own grid with **OK**, **Possible**, or **No**. The author can publish a color-coded table of named ballots and the best meeting times, or just the totals for each slot.

## Build and publish a poll

```python
import json
from pathlib import Path
from edsl.examples.shared_state.live_status.when_to_meet import build_grid_poll

survey, schema = build_grid_poll(
    days=["Tue", "Wed", "Thu"],
    times=["10 am ET", "1 pm ET", "3 pm ET"],
    live_results_slug="when-to-meet",
    publish_respondents=True,
)
survey.save("meeting.ep")
Path("humanize.json").write_text(json.dumps(schema, indent=2))
```

```sh
ep validate --file meeting.ep
ep humanize schema validate --survey meeting.ep --schema humanize.json
ep humanize create --survey meeting.ep --schema humanize.json --name "When can we meet?"
```

Read `data.live_results_url` from the creation receipt. With this slug the page is served at `/live/when-to-meet` and linked on the respondent’s thank-you screen. With `publish_respondents=True`, the name question tells participants that anyone with the link can see their display name and selections. Leave this option at its default of `False` to publish aggregate counts only. Omit `live_results_slug` when building a poll that should only show earlier responses inside the questionnaire.

## Connect the matrix to shared state

The example uses one ordinary `QuestionMatrix` item per day/time pair. The Humanize schema sets `questions.availability.format.type` to `paint`. Its `grid` maps each row and column to an item. For instance, the coordinate at row “10 am ET” and column “Tue” maps to “Tue 10 am ET”. A respondent can paint several cells with one drag and then switch brushes to correct a single cell. The saved answer maps each item to the chosen option. Other surveys can use the same renderer with their own axes, item keys, and options.

The survey attaches a read and a write to a board shared by respondents in the same deployment.

```python
Survey([
    name,
    board.read(),
    availability,
    board.respond(
        who=current.agent.respondent_id,
        label=name.answer,
        answer=availability.answer,
    ),
])
```

The read after the name question populates a read-only table of named ballots. Each new respondent starts with a blank grid. The write stores the completed answer under the Humanize respondent ID. Two respondents may have the same display name. Repeating the write for the same ID replaces that person’s ballot. The named public view projects one row per ballot, with the display name followed by each slot. The `choice_matrix` setting on `dashboard_table` identifies the positive, tentative and negative choice labels. Coopr counts each column and recommends the slots with the fewest negative responses, breaking ties by the most positive responses. It displays every remaining tie. An empty poll or a unanimous rejection produces no recommendation.

To rehearse, keep the progress page open and complete two distinct test attempts. Mark one slot **OK** in the first and **Possible** in the second. The second respondent should see the first ballot on entering the grid. The progress page should refresh to two respondents and show one OK, one Possible, and zero No for that slot.
