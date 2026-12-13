"""Choice predicates shared by native interviews and grouped Humanize pages."""

from __future__ import annotations
from copy import copy
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field


class ChoiceSelected(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")]
    option: str


class ChoiceGroup(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operator: Literal["all", "any"]
    terms: list[ChoiceSelected | ChoiceGroup] = Field(min_length=1)


ChoiceCondition = ChoiceSelected | ChoiceGroup


def choice_tests(condition):
    if isinstance(condition, ChoiceSelected):
        yield condition
    else:
        for term in condition.terms:
            yield from choice_tests(term)


def is_visible(condition: ChoiceCondition, answers: dict) -> bool:
    if isinstance(condition, ChoiceSelected):
        value = answers.get(condition.source)
        return (
            condition.option in value
            if isinstance(value, list)
            else value == condition.option
        )
    combine = all if condition.operator == "all" else any
    return combine(is_visible(term, answers) for term in condition.terms)


def choice_skip_expression(condition: ChoiceCondition, survey) -> str:
    def positive(term):
        if isinstance(term, ChoiceGroup):
            join = " and " if term.operator == "all" else " or "
            return "(" + join.join(positive(child) for child in term.terms) + ")"
        name = term.source
        answer = "{{ " + name + ".answer if " + name + " else 'None' }}"
        label = repr(term.option).replace("{", r"\x7b").replace("}", r"\x7d")
        if survey[name].question_type == "checkbox":
            return f"{label} in ({answer} or [])"
        return f"{answer} == {label}"

    return f"not ({positive(condition)})"


def group_navigation_survey(survey, conditions):
    """Leave exactly the page's interactive predicates for the respondent form."""
    from .rules.rule_collection import RuleCollection
    from .survey_navigator import SurveyNavigator

    if not conditions:
        return survey
    deferred = {
        (survey.question_name_to_index[name], choice_skip_expression(condition, survey))
        for name, condition in conditions.items()
    }
    rules = survey.rule_collection
    retained = [
        rule
        for rule in rules
        if not (
            rule.before_rule
            and rule.next_q == rule.current_q + 1
            and (rule.current_q, rule.expression) in deferred
        )
    ]
    view = copy(survey)
    view.rule_collection = RuleCollection(
        rules.num_questions, retained, rules.question_name_to_index
    )
    view._navigator = SurveyNavigator(view)
    return view


def validate_in_page_conditions(survey, conditions, presentation):
    if conditions and presentation != "group":
        raise ValueError("In-page conditions require group presentation.")
    if not conditions:
        return
    from ..coop.coop_humanize_schema import _is_background_question

    positions = survey.question_name_to_index
    shuffled = {
        name
        for block in survey.question_order["blocks"]
        if block["method"] == "permute"
        for name in block["questions"]
    }
    for name, condition in conditions.items():
        if name not in positions:
            raise ValueError(f"Unknown conditional question {name!r}.")
        if _is_background_question(survey[name]) or name in shuffled:
            raise ValueError(f"{name!r} needs a fixed position on a respondent page.")
        group = survey.get_question_group(name)
        for term in choice_tests(condition):
            if (
                group is None
                or term.source not in positions
                or term.source in shuffled
                or survey.get_question_group(term.source) != group
                or positions[term.source] >= positions[name]
            ):
                raise ValueError(
                    f"{name!r} needs an earlier source on its page: {term.source!r}."
                )
            q = survey[term.source]
            if (
                _is_background_question(q)
                or q.question_type not in ("multiple_choice", "checkbox")
                or not isinstance(q.question_options, list)
                or term.option not in q.question_options
            ):
                raise ValueError(f"Unknown choice {term.option!r} for {term.source!r}.")
