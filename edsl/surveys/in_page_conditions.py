"""Choice predicates shared by native interviews and grouped Humanize pages."""

from __future__ import annotations
from copy import copy
import json
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class TextNotEmpty(BaseModel):
    """Show a follow-up while the specified free-text answer is nonempty."""

    model_config = ConfigDict(extra="forbid")
    source: Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")]
    operator: Literal["text_not_empty"]


class ChoiceSelected(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")]
    option: str


class ChoiceNotSelected(ChoiceSelected):
    """A visible choice source can be unanswered. A hidden one cannot match."""

    operator: Literal["not_selected"]


class WriteInChoice(ChoiceSelected):
    """Match the selected label independently of its optional typed suffix."""

    operator: Literal["write_in_selected", "write_in_not_selected"]


def checkbox_write_in_test(name, label, *, include_bare, allow_missing):
    """Test list entries in Jinja so respondent text never becomes rule code."""
    values = f"{name}.answer or []"
    if allow_missing:
        values = f"({values}) if {name} else []"

    # Keep the first n characters, with no ellipsis, word boundary or leeway.
    # Submitted answers have already passed the nonblank text validator.
    prefix = label + ": "
    prefixes = f'({values}) | map("truncate", {len(prefix)}, true, "", 0) | list'
    test = f"{literal(prefix)} in ({prefixes})"
    if include_bare:
        test = f"{literal(label)} in ({values}) or {test}"
    return "'{{ " + test + " }}' == 'True'"


def literal(text):
    return (
        json.dumps(text, ensure_ascii=False).replace("'", r"\u0027")
        .replace("{", r"\u007b").replace("}", r"\u007d")
    )


class MatrixCellSelected(ChoiceSelected):
    row: str

    def expression(self, *, selected=True, multiple=False):
        test = self.template_test(selected=selected, multiple=multiple)
        return "'{{ " + test + " }}' == 'True'"

    def template_test(self, *, selected=True, multiple=False):
        # The respondent can skip a prior matrix or omit an optional row.
        # Neither is a submitted choice. Render only a boolean into the rule.
        name = self.source
        row, option = literal(self.row), literal(self.option)
        op = "==" if selected else "!="
        cell = f"{name}.answer[{row}]"
        if multiple:
            membership = "in" if selected else "not in"
            match = f"{cell} is sequence and {cell} is not string and {option} {membership} {cell}"
        else:
            match = f"{cell} {op} {option}"
        return (
            f"{name} is defined and {name}.answer is mapping and "
            f"{row} in {name}.answer and {cell} is not none and {match}"
        )


class IntegerTotal(BaseModel):
    """Compare completed whole-number entries on the same page."""

    model_config = ConfigDict(extra="forbid")
    operator: Literal["sum_equal", "sum_not_equal"]
    sources: list[Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")]] = Field(min_length=2)
    total: int = Field(strict=True, ge=-(2**53 - 1), le=2**53 - 1)

    @field_validator("sources")
    @classmethod
    def distinct_sources(cls, sources):
        if len(set(sources)) != len(sources):
            raise ValueError("List each numerical source only once.")
        return sources


class ChoiceGroup(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operator: Literal["all", "any"]
    terms: list[MatrixCellSelected | WriteInChoice | ChoiceSelected | ChoiceNotSelected | TextNotEmpty | IntegerTotal | ChoiceGroup] = Field(min_length=1)


ChoiceCondition = MatrixCellSelected | WriteInChoice | ChoiceSelected | ChoiceNotSelected | TextNotEmpty | IntegerTotal | ChoiceGroup


def choice_tests(condition):
    if isinstance(condition, (ChoiceSelected, TextNotEmpty, IntegerTotal)):
        yield condition
    else:
        for term in condition.terms:
            yield from choice_tests(term)


def choice_sources(condition):
    for term in choice_tests(condition):
        if isinstance(term, IntegerTotal):
            yield from term.sources
        else:
            yield term.source


def negative(term):
    return isinstance(term, ChoiceNotSelected) or (
        isinstance(term, WriteInChoice) and term.operator == "write_in_not_selected"
    )


def is_visible(condition: ChoiceCondition, answers: dict) -> bool:
    if isinstance(condition, IntegerTotal):
        values = [answers.get(name) for name in condition.sources]
        try:
            values = [float(v) if isinstance(v, str) else v for v in values]
        except ValueError:
            return False
        if any(type(value) not in (int, float) or not (-2**53 < value < 2**53)
               or int(value) != value for value in values):
            return False
        return (sum(map(int, values)) == condition.total) == (condition.operator == "sum_equal")
    if isinstance(condition, TextNotEmpty):
        value = answers.get(condition.source)
        return isinstance(value, str) and len(value) > 0
    if isinstance(condition, ChoiceSelected):
        value = answers.get(condition.source)
        if isinstance(condition, MatrixCellSelected):
            return isinstance(value, dict) and value.get(condition.row) == condition.option
        selected = (
            condition.option in value
            if isinstance(value, list)
            else value == condition.option
        )
        if isinstance(condition, WriteInChoice):
            selected = selected or any(
                isinstance(entry, str) and entry.startswith(condition.option + ": ")
                for entry in (value if isinstance(value, list) else [value])
            )
        if negative(condition):
            return condition.source in answers and not selected
        return selected
    combine = all if condition.operator == "all" else any
    return combine(is_visible(term, answers) for term in condition.terms)


def choice_skip_expression(condition: ChoiceCondition, survey) -> str:
    def positive(term):
        if isinstance(term, ChoiceGroup):
            join = " and " if term.operator == "all" else " or "
            return "(" + join.join(positive(child) for child in term.terms) + ")"
        if isinstance(term, IntegerTotal):
            # Rule.evaluate wraps strings in repr(). Convert only numbers and
            # propagate missing entries instead of adding them as zeros.
            answers = [
                "{{ " + name + ".answer | trim(\"'\") | float(None) if " + name + " else None }}"
                for name in term.sources
            ]
            guards = " and ".join(f"{answer} != None" for answer in answers)
            comparison = "==" if term.operator == "sum_equal" else "!="
            return f"({guards} and ({' + '.join(answers)}) {comparison} {term.total})"
        if isinstance(term, TextNotEmpty):
            name = term.source
            # Rule.evaluate renders string answers with repr(), so even
            # empty text has quotes inside Jinja. Compare after rendering.
            answer = f"{{{{ {name}.answer if {name} and {name}.answer else 'None' }}}}"
            return answer + " not in [None, '']"
        if isinstance(term, MatrixCellSelected):
            return term.expression()
        name = term.source
        answer = "{{ " + name + ".answer if " + name + " else 'None' }}"
        label = repr(term.option).replace("{", r"\x7b").replace("}", r"\x7d")
        multiple = survey[name].question_type in ("checkbox", "checkbox_with_other")
        if isinstance(term, WriteInChoice):
            if multiple:
                match = checkbox_write_in_test(name, term.option, include_bare=True, allow_missing=True)
            else:
                # The template renderer quotes scalar strings. Compare the
                # decoded value in the rule, including the optional suffix.
                prefix = literal(term.option + ": ")
                match = f"({answer} == {label} or ({answer} or '')[:{len(term.option)+2}] == {prefix})"
        elif multiple:
            match = f"{label} in ({answer} or [])"
        else:
            match = f"{answer} == {label}"
        return f"not ({match})" if negative(term) else match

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
        for source in choice_sources(condition):
            if (
                group is None
                or source not in positions
                or source in shuffled
                or survey.get_question_group(source) != group
                or positions[source] >= positions[name]
            ):
                raise ValueError(
                    f"{name!r} needs an earlier source on its page: {source!r}."
                )
        for term in choice_tests(condition):
            if isinstance(term, IntegerTotal):
                # JavaScript, Python and EDSL must agree even when large values cancel.
                magnitude = 0
                for source in term.sources:
                    q = survey[source]
                    if (q.question_type != "numerical" or q.max_decimal_places != 0
                            or q.permissive or source in conditions or _is_background_question(q)
                            or not all(type(n) in (int, float) and abs(n) < 2**53
                                       for n in (q.min_value, q.max_value))):
                        raise ValueError(f"{source!r} must be a visible, bounded whole-number question.")
                    magnitude += max(abs(q.min_value), abs(q.max_value))
                if magnitude >= 2**53:
                    raise ValueError("Page total exceeds the exact integer range.")
                continue
            if negative(term) and term.source in conditions:
                raise ValueError("Negative choices need a source visible throughout the page.")
            q = survey[term.source]
            if isinstance(term, TextNotEmpty):
                if q.question_type != "free_text":
                    raise ValueError(f"{term.source!r} must be a free-text question.")
                continue
            if isinstance(term, MatrixCellSelected):
                valid_source = q.question_type == "matrix" and term.row in q.question_items
            elif q.question_type in ("multiple_choice_with_other", "checkbox_with_other"):
                labels = getattr(q, "write_in_options", None) or {q.other_option_text}
                valid_source = (
                    isinstance(q.question_options, list)
                    and isinstance(term, WriteInChoice) == (term.option in labels)
                    and not any(
                        str(option).startswith(label + ": ")
                        for option in q.question_options for label in labels
                    )
                )
            else:
                valid_source = not isinstance(term, WriteInChoice) and q.question_type in (
                    "multiple_choice", "checkbox"
                )
            if (
                _is_background_question(q)
                or not valid_source
                or not isinstance(q.question_options, list)
                or term.option not in q.question_options
            ):
                raise ValueError(f"Unknown choice {term.option!r} for {term.source!r}.")
