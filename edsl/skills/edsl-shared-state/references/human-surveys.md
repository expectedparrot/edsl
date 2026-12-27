# Shared state in human surveys

A survey with state steps can be published for human respondents as it is. Everyone
who answers shares the state, so quotas fill and assignments stay balanced across
respondents who take the survey at the same time.

Read this before publishing a survey with shared state, or when someone asks which arm
a respondent was assigned to, why they were screened out, or how full a quota is.

Choose the design before building the survey. For independent draws, use the randomization guide in `edsl:edsl-surveys`. For a single stimulus per response, ordered scenarios can rotate versions. Use shared state when the next assignment depends on earlier responses. See [quotas, live polls and averages](quotas-and-live-results.md).

## Publish

```python
from edsl import QuestionCompute, QuestionNumerical, Survey
from edsl.sharedstate import SharedState, SharedStateMap, balanced_allocator, current

states = SharedStateMap(SharedState(balance=balanced_allocator(["A", "B"])))
balance = states.by("study").balance
survey = Survey([
    balance.allocate(respondent_id=current.agent.respondent_id),
    balance.read(),
    QuestionCompute(
        question_name="arm",
        question_text="{{ shared_state.balance.alternative }}",
        result_type="text",
    ),
    QuestionNumerical(
        question_name="fair_price",
        question_text="Package {{ arm.answer }}: what is a fair price, in dollars?",
    ),
])
survey.git.save("survey.ep")
```

```bash
ep humanize create --survey survey.ep --name "Price study"
```

- **`current.agent.respondent_id` always has a value, but what it means depends on the
  agent list.** Only surveys with an agent list know who a respondent is: there, it's the
  respondent's ID, so someone who answers twice keeps their arm. Without one, it's the
  response's ID (`agent.response_uuid` in the results), so someone who answers twice
  counts as two people. If agents have a trait named `respondent_id`, that is used
  instead, so its values must be unique unless people should share an identity.
- **Any other trait must come from an agent list.** A scope such as
  `states.by(current.agent.country)` needs every respondent to have that trait.
- **Save what matters as an answer.** The `arm` question above puts the arm in the
  results beside the other answers.
- **Each published survey starts with fresh state.** Publishing the same survey again
  doesn't continue the first one's quotas.
- **State steps can't be changed after publishing.** Publish a new human survey.

## What isn't supported

`ep humanize create` and `survey.humanize()` refuse these before uploading anything. The
error names the questions or machines.

| Not supported with shared state | Do this instead |
|---|---|
| More than one `SharedStateMap` | Put the machines in one `SharedState` |
| Interview questions | Leave them out of the survey |
| Thinking, image generation, AI detection or random questions | Leave them out of the survey; `QuestionCompute` works |
| `time_limit` on a question | Remove it |
| State steps on grouped pages (`"presentation": "group"`) | Use `"question"`, or put each step on a `QuestionCompute` in a group of its own |

Offline surveys (`edsl:edsl-offline-surveys`) can't use shared state at all.

## Keep state steps on every required path

- Write only answers that will be available on that path. Routing or sampling can omit a source question and leave a write with no value. Require a numerical answer before a numeric write, since a blank answer cannot supply a number.
- Place a read immediately before its consumer. Skipping the question that owns the read skips the read too. A later page can then show unresolved template text.
- Edit the survey in EDSL. The visual Builder refuses shared state. Recheck the restrictions above before patching a live survey, especially time limits and grouped pages.

## Test with previews

Runway renders static layout. For a local check without model calls, try `ep state explore survey.ep` or follow the [CLI examples](cli.md) to stress-test a machine.

Open the `preview_url` that publishing returns. A survey's previews share a state of
their own, so testing never uses up respondents' places. Previews add up: a quota filled
while testing stays full for later previews. To start over, publish a new human survey.

Use `--preview` (`preview=True`) on any command below to see the previews' state.

## Get the state back

```bash
ep humanize state current <uuid>                              # each machine's values now
ep humanize state events <uuid> --result rejected             # writes the rules refused
ep humanize state events <uuid> --response <response-uuid>    # one respondent's path
ep humanize state events <uuid> --all --output events.jsonl   # everything
```

In Python: `coop.get_human_survey_state(uuid)`,
`coop.get_all_human_survey_state_events(uuid, result=..., machine=..., response_uuid=...)`.

Events are oldest first. What to look at:

- **`result`**: `applied`, `noop` (nothing changed), `rejected` or `read`.
- **`reason_code`**: why a write was rejected, as the machine defines it.
- **`changes`**: each value an applied write changed, with its `path`, `before` and `after`.
- **`value`**: what a read gave the survey page.
- **`question`** and **`position`**: the question the step ran `before` or `after`.
- **`response_uuid`**: matches `agent.response_uuid` in the results.

To get a value that wasn't saved as an answer, match reads to the results:

```python
reads = coop.get_all_human_survey_state_events(uuid, machine="balance", result="read")
# Oldest first, so a later read replaces an earlier one.
arms = {event["response_uuid"]: event["value"]["alternative"] for event in reads}

results = coop.get_human_survey_responses(uuid)
for response_uuid, price in results.select(
    "agent.response_uuid", "answer.fair_price"
).to_list():
    print(arms.get(response_uuid), price)
```

State changes include respondents who started and didn't finish, so counts can be higher
than the number of completed responses. Report them as assignments or reservations.

Each result has a `next_cursor`. Pass it as `--after`, with the same filters, to get only
newer events.

### Scopes

`current` shows one scope, by default the one used last. When the survey shares state by
group, list the scopes and pass a `key`:

```bash
ep humanize state scopes <uuid>
ep humanize state current <uuid> --scope '"US"'
```

A text scope's key includes its double quotes, so wrap it in single quotes.

`ep results state` is for runs with models. It doesn't show a human survey's state.
