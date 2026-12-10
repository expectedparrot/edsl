# Survey quota for five women and five men

Recruit five respondents who select **Woman** and five who select **Man**. Ask about gender at the start of the survey. For each group, the first five eligible respondents whose screener answers commit get the places. If five women arrive first, the next woman is screened out and the next man can still enter. When both groups reach five, new arrivals finish before seeing the gender question.

Here a place counts at **admission**. Someone who leaves after qualifying still occupies their place. The other answer options, **Another gender** and **Prefer not to answer**, end this particular study at the screener.

## Use the packaged survey

```python
from edsl.examples.shared_state.live_status.recruitment import build_survey

survey, states = build_survey()
survey.save("gender-quota.ep")
```

The builder includes a dashboard table with admissions and the target for each stratum. To adapt it, the following blocks show how the machine and questionnaire fit together.

## Construct the quota machine

Run the Python blocks in order. The machine keeps one admission per respondent ID. Deriving counts from that map makes a retry safe. The capacity check and the reservation belong in the same command so that two people competing for the last place cannot both get it.

```python
from edsl.sharedstate import (
    Command, Machine, SharedState, SharedStateMap, StateType, arg, constant,
    current, current_value, dashboard_table, field, put, record, reduce, require, state_field, when,
)

limits = {"Woman": 5, "Man": 5}
admissions = field("admissions")
person, answer = arg("respondent_id"), arg("gender")
capacity = constant("limits")
counts = reduce("count_by", admissions.values())
women = counts.get("Woman", 0)
men = counts.get("Man", 0)
full = (women >= capacity.get("Woman")) & (men >= capacity.get("Man"))
known = admissions.contains(person)
my_group = admissions.get(current_value("respondent_id", ""))

machine = Machine(
    name="GenderQuota",
    constants={"limits": limits},
    fields={
        "admissions": state_field(
            StateType.map(StateType.text(), StateType.choice(list(limits))), {}
        )
    },
    commands={
        "screen": Command(
            inputs={"respondent_id": StateType.text(), "gender": StateType.text()},
            effects=(
                require(person.stripped().length() > 0, code="missing_id"),
                require(capacity.contains(answer), code="outside_quota_groups"),
                require(~known | (admissions.get(person) == answer), code="changed_group"),
                when(~known, require(counts.get(answer, 0) < capacity.get(answer),
                                     code="group_full")),
                put("admissions", person, answer, once=True),
            ),
        )
    },
    complete_when=full,
    view={
        "status": dashboard_table(
            "Recruitment by stratum",
            columns={"group": "Group", "filled": "Admitted", "target": "Target"},
            rows=[record(group=label, filled=counts.get(label, 0), target=n)
                  for label, n in limits.items()],
        ),
        "accepting": ~full,
        "my_group": my_group,
        "counts": record(women=women, men=men),
    },
)
```

## Attach the machine to the survey

Use one fixed `"study"` scope so everyone in the deployment draws from the same ten places. The initial read lets a full study close early. The read **after** `screen` tells the survey whether this person's reservation actually succeeded. That second read determines who sees the main question, including the person who took the last place.

```python
from edsl import QuestionCompute, QuestionFreeText, QuestionMultipleChoice, Survey

states = SharedStateMap(SharedState(quota=machine))
quota = states.by("study").quota

enrollment = QuestionCompute(
    question_name="enrollment",
    question_text="{{ 'open' if shared_state.quota.accepting or shared_state.quota.my_group else 'closed' }}",
)
gender = QuestionMultipleChoice(
    question_name="gender",
    question_text="What is your gender?",
    question_options=["Woman", "Man", "Another gender", "Prefer not to answer"],
)
decision = QuestionCompute(
    question_name="admission",
    question_text="{{ 'admitted' if shared_state.quota.my_group == gender.answer else 'screened_out' }}",
)
main = QuestionFreeText(
    question_name="experience",
    question_text="What would you most like to improve about your experience?",
)

survey = Survey([
    quota.read(), enrollment, gender,
    quota.screen(respondent_id=current.agent.respondent_id, gender=gender.answer),
    quota.read(), decision, main,
])
survey.add_stop_rule(enrollment, "{{ enrollment.answer }} == 'closed'")
survey.add_stop_rule(decision, "{{ admission.answer }} == 'screened_out'")
survey.save("gender-quota.ep")
```

Coopr supplies `respondent_id`. Returning to the same admitted identity and group uses its existing reservation. Separate anonymous attempts can receive separate IDs.

## Rehearse the screen

Validate the package locally. To field a fresh test deployment, use the second command and open its respondent URL in distinct attempts. Preview attempts have isolated state.

```sh
ep validate --file gender-quota.ep
ep humanize create --survey gender-quota.ep --name "Five women and five men"
```

| On a fresh test deployment | What the respondent sees | Admitted women / men |
| --- | --- | --- |
| Select **Another gender** or **Prefer not to answer** | Survey ends after the screener | 0 / 0 |
| Five new respondents each select **Woman** | Each sees the main question | 5 / 0 |
| A sixth woman submits while places remain for men | Survey ends after the screener | 5 / 0 |
| Four men qualify, then two more men compete for the final place | Exactly one of the last two sees the main question | 5 / 5 |
| A new respondent opens the survey | Survey ends before asking gender | 5 / 5 |

The same limits apply if men fill their quota first. Open **Shared state** in the deployment dashboard to inspect the committed admissions.
