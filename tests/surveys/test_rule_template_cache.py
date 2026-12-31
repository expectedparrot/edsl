"""Compiling a routing expression once must not retain interview data."""

from unittest.mock import patch

import pytest

from edsl.surveys.rules.rule import Rule, SurveyRuleCannotEvaluateError, _routing_template


def test_reused_template_has_a_fresh_context():
    rule = Rule.example()
    _routing_template.cache_clear()
    assert rule.evaluate({"q1": "yes"})
    assert not rule.evaluate({"q1": "no"})
    with pytest.raises(SurveyRuleCannotEvaluateError):
        rule.evaluate({})
    assert _routing_template.cache_info().misses == 1
    assert _routing_template.cache_info().hits == 2


def test_reused_template_draws_again():
    rule = Rule(current_q=1, expression="{{ q1.answer }} == randint(1, 2)",
                question_name_to_index={"q1": 0}, priority=1, next_q=2)
    with patch("random.randint", side_effect=[1, 2]) as draw:
        assert rule.evaluate({"q1": 1})
        assert not rule.evaluate({"q1": 1})
        assert draw.call_count == 2
