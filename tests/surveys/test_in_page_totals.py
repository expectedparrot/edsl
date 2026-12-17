import pytest
from pydantic import ValidationError

from edsl import QuestionFreeText, QuestionNumerical, Survey
from edsl.surveys.in_page_conditions import (
    ChoiceGroup, IntegerTotal, choice_skip_expression, choice_sources, group_navigation_survey,
    is_visible, validate_in_page_conditions,
)


def page(limit=100, digits=0):
    survey = Survey([
        QuestionNumerical(question_name=name, question_text=name, min_value=0, max_value=limit,
                          max_decimal_places=digits) for name in ("one", "two", "three")
    ] + [QuestionFreeText(question_name="check", question_text="Explain")])
    survey.add_question_group("one", "check", "page")
    return survey


@pytest.mark.parametrize("operator", ["sum_equal", "sum_not_equal"])
def test_serialized_total(operator):
    survey = page()
    test = IntegerTotal(operator=operator, sources=["one", "two", "three"], total=100)
    condition = ChoiceGroup(operator="all", terms=[test])
    assert list(choice_sources(condition)) == test.sources
    validate_in_page_conditions(survey, {"check": condition}, "group")
    survey.add_skip_rule("check", choice_skip_expression(condition, survey))
    saved = Survey.from_dict(survey.to_dict())
    skip, = saved.rule_collection.applicable_rules(3, before_rule=True)
    view = group_navigation_survey(saved, {"check": condition})
    assert not list(view.rule_collection.applicable_rules(3, before_rule=True))
    for last in (0, 1, 50, 51, None):
        values = {"one": 0, "two": 50, "three": last}
        visible = last is not None and ((last == 50) == (operator == "sum_equal"))
        assert is_visible(condition, values) == visible
        assert bool(skip.evaluate(values)) != visible
    for invalid in (True, "", "NA", 2.5, float("inf")):
        assert not is_visible(test, {"one": invalid, "two": 50, "three": 50})
    assert not is_visible(test, {"two": 50, "three": 50})
    for values in [{}, {"one": "", "two": 50, "three": 50}, {"one": "0", "two": 50, "three": "50"}]:
        assert bool(skip.evaluate(values)) != is_visible(test, values)


def test_total_constraints():
    def test(*names):
        return IntegerTotal(operator="sum_equal", sources=list(names), total=100)

    for names in [("one",), ("one", "one"), ("one", "x + y")]:
        with pytest.raises(ValidationError):
            test(*names)
    valid = test("one", "two")
    for survey, condition in [(page(), test("one", "check")), (page(), test("two", "absent")),
                              (page(digits=1), valid), (page(limit=2**52), valid)]:
        with pytest.raises(ValueError):
            validate_in_page_conditions(survey, {"check": condition}, "group")
