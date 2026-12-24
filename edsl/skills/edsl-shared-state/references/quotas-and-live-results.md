# Quotas and live results in human surveys

Each example builds a separate Survey. Follow [publishing and testing](human-surveys.md) to deploy one. The examples share one scope across the study and record the first value per `respondent_id`. A repeat visit with the same ID does not replace that value. Without an agent list a fresh response gets a fresh ID.

## Screen against group quotas

Admit up to 60 daily and 60 weekly coffee drinkers. The check and reservation happen in the same command, so two people cannot take the last place. Store the decision in `answer.screen` and stop before the main question for anyone screened out.

```python
from edsl import QuestionCompute, QuestionFreeText, QuestionMultipleChoice, Survey
from edsl.sharedstate import (
    Command, Machine, SharedState, SharedStateMap, StateType,
    arg, constant, current, field, put, reduce, require, state_field, when,
)


def quota_machine(limits):
    """Admit respondents until each group in `limits` is full."""
    admitted = field("admitted")
    respondent, group = arg("respondent_id"), arg("group")
    is_new = ~admitted.contains(respondent)
    filled = reduce("count_by", admitted.values())
    places = constant("limits")
    return Machine(
        name="Quota",
        constants={"limits": limits},
        fields={
            "admitted": state_field(
                StateType.map(StateType.text(), StateType.text()), {}
            )
        },
        commands={
            "admit": Command(
                inputs={"respondent_id": StateType.text(), "group": StateType.text()},
                effects=(
                    when(is_new, require(places.contains(group), code="not_eligible")),
                    when(
                        is_new,
                        require(
                            filled.get(group, 0) < places.get(group), code="quota_full"
                        ),
                    ),
                    put("admitted", respondent, group, once=True),
                ),
            )
        },
        view={"is_admitted": admitted.contains(current("respondent_id", ""))},
    )


states = SharedStateMap(SharedState(quota=quota_machine({"Daily": 60, "Weekly": 60})))
quota = states.by("study").quota

q_frequency = QuestionMultipleChoice(
    question_name="frequency",
    question_text="How often do you drink coffee?",
    question_options=["Daily", "Weekly", "Less often"],
)
q_screen = QuestionCompute(
    question_name="screen",
    question_text="{{ 'in' if shared_state.quota.is_admitted else 'out' }}",
    result_type="text",
)
q_reason = QuestionFreeText(
    question_name="reason", question_text="Why do you drink coffee?"
)

survey = Survey([
    q_frequency,
    quota.admit(respondent_id=current.agent.respondent_id, group=q_frequency.answer),
    quota.read(),
    q_screen,
    q_reason,
])
survey.add_stop_rule("screen", "{{ screen.answer }} != 'in'")
```

Use exact answer labels as keys. A missing group gives `not_eligible` and a full group gives `quota_full`. Reservations persist when people drop out. Report admissions, screen-outs and completions separately. To test, lower a limit to one in a test copy, try two distinct IDs for that group and inspect `ep humanize state events UUID --preview --result rejected`. Also try an ineligible group and a repeat ID.

## Show live poll results

Ask, record the vote, read the updated counts, then display a message. The page shows a snapshot at the read. Later votes do not refresh it. Display results after questions they could influence unless the design studies that influence.

Show aggregates only. Keep other respondents’ free text private. The examples suppress the display below ten responses. Choose a threshold and group breakdown appropriate for the study, including the risk of inferring a single vote by comparing successive totals.

```python
from edsl import QuestionMultipleChoice, Survey
from edsl.questions import SurveyMessage
from edsl.sharedstate import (
    Command, Machine, SharedState, SharedStateMap, StateType,
    arg, current, field, put, reduce, state_field,
)

votes = field("votes")
poll_machine = Machine(
    name="Poll",
    constants={},
    fields={"votes": state_field(StateType.map(StateType.text(), StateType.text()), {})},
    commands={
        "vote": Command(
            inputs={"respondent_id": StateType.text(), "choice": StateType.text()},
            effects=(put("votes", arg("respondent_id"), arg("choice"), once=True),),
        )
    },
    view={"counts": reduce("count_by", votes.values()), "total": votes.length()},
)
poll = SharedStateMap(SharedState(poll=poll_machine)).by("study").poll

q_activity = QuestionMultipleChoice(
    question_name="activity",
    question_text="What should we do this weekend?",
    question_options=["Hiking", "Sailing", "Beach day"],
)

RESULTS = """
{%- set poll = shared_state.poll -%}
{%- if poll.total < 10 -%}
Thanks for voting! Results appear once 10 people have voted.
{%- else -%}
**Results so far**

| Activity | Share | Votes |
|:--|--:|--:|
{% for option in ["Hiking", "Sailing", "Beach day"] -%}
{%- set n = poll.counts.get(option, 0) -%}
| {% if option == activity.answer %}**{{ option }}** (your selection){% else %}{{ option }}{% endif %} | {{ (100 * n / poll.total) | round | int }}% | {{ n }} |
{% endfor %}
{{ poll.total }} votes recorded.
{%- endif -%}
"""
results_page = SurveyMessage(question_name="poll_results", question_text=RESULTS)

survey = Survey([
    q_activity,
    poll.vote(respondent_id=current.agent.respondent_id, choice=q_activity.answer),
    poll.read(),
    results_page,
])
```

List all choices in the Markdown table so options with zero votes appear. Keep labels free of table delimiters. On accounts approved for JavaScript, a chart can read the rendered table. Keep the table accessible and skip charting when the table is absent. See `edsl:edsl-human-survey-javascript`.

## Compare with the average

Keep the numerical question required. The machine stores one number per ID and exposes only the mean and count. Use `reduce("median", amounts.values())` for a median and update the field and label together.

```python
from edsl import QuestionNumerical, Survey
from edsl.questions import SurveyMessage
from edsl.sharedstate import (
    Command, Machine, SharedState, SharedStateMap, StateType,
    arg, current, field, put, reduce, state_field,
)

amounts = field("amounts")
average_machine = Machine(
    name="Average",
    constants={},
    fields={"amounts": state_field(StateType.map(StateType.text(), StateType.number()), {})},
    commands={
        "add": Command(
            inputs={"respondent_id": StateType.text(), "amount": StateType.number()},
            effects=(put("amounts", arg("respondent_id"), arg("amount"), once=True),),
        )
    },
    view={"mean": reduce("mean", amounts.values()), "total": amounts.length()},
)
prices = SharedStateMap(SharedState(prices=average_machine)).by("study").prices

q_price = QuestionNumerical(
    question_name="price", question_text="What is a fair price, in dollars?", min_value=0
)
comparison = SurveyMessage(
    question_name="comparison",
    question_text=(
        "You said **${{ price.answer }}**."
        "{% if shared_state.prices.total >= 10 %} The average of"
        " {{ shared_state.prices.total }} answers is"
        " **${{ shared_state.prices.mean | round(2) }}**.{% endif %}"
    ),
)

survey = Survey([
    q_price,
    prices.add(respondent_id=current.agent.respondent_id, amount=q_price.answer),
    prices.read(),
    comparison,
])
```

Test both sides of the threshold through the deployed `preview_url`. For a quick check, use a separate test deployment with the threshold set to two. Try three distinct IDs and check the first hidden result, counts, and averages. Preview state stays separate from live responses. To reconstruct the snapshot for a preview response, run `ep humanize state events UUID --preview --result read --response RESPONSE_UUID`. Omit `--preview` for live data. Use Results for submitted answers.
