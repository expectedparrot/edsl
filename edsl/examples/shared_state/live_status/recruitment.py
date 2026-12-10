"""Recruit five people in each of two research strata, counting admissions."""

from edsl import QuestionCompute, QuestionFreeText, QuestionMultipleChoice, Survey

from edsl.sharedstate import (
    Command,
    Machine,
    SharedState,
    SharedStateMap,
    StateType,
    arg,
    constant,
    current,
    current_value,
    dashboard_table,
    field,
    put,
    record,
    reduce,
    require,
    state_field,
    when,
)


def build_survey(*, state_id="recruitment"):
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
                    require(
                        ~known | (admissions.get(person) == answer),
                        code="changed_group",
                    ),
                    when(
                        ~known,
                        require(
                            counts.get(answer, 0) < capacity.get(answer),
                            code="group_full",
                        ),
                    ),
                    put("admissions", person, answer, once=True),
                ),
            )
        },
        complete_when=full,
        view={
            "status": dashboard_table(
                "Recruitment by stratum",
                columns={"group": "Group", "filled": "Admitted", "target": "Target"},
                rows=[
                    record(group=group, filled=counts.get(group, 0), target=n)
                    for group, n in limits.items()
                ],
            ),
            "accepting": ~full,
            "my_group": my_group,
            "counts": record(women=women, men=men),
        },
    )

    states = SharedStateMap(SharedState(quota=machine), state_id=state_id)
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

    survey = Survey(
        [
            quota.read(),
            enrollment,
            gender,
            quota.screen(
                respondent_id=current.agent.respondent_id, gender=gender.answer
            ),
            quota.read(),
            decision,
            main,
        ]
    )
    survey.add_stop_rule(enrollment, "{{ enrollment.answer }} == 'closed'")
    survey.add_stop_rule(decision, "{{ admission.answer }} == 'screened_out'")
    return survey, states
