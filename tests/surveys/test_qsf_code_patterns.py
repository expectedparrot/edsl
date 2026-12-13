"""Translate patterns to explicit membership tests only for guaranteed codes."""

import pytest

from edsl.interop.qsf.treatment import field_predicate, matching_field_values


def test_compile_search_to_literal_membership():
    field = "Cond"
    domain = {"LRGC", "LRGNC", "HRGC", "HRGNC"}
    test = dict(LogicType="EmbeddedField", Operator="MatchesRegex", LeftOperand=field)
    fields = {field: ("assigned", domain)}
    for pattern, expected in [
        ("LR*", {"LRGC", "LRGNC"}),
        ("..GC", {"LRGC", "HRGC"}),
        ("GNC$", {"LRGNC", "HRGNC"}),
        ("^HR.G$", set()),
        ("^HR", {"HRGC", "HRGNC"}),
        ("R.G?", domain),
    ]:
        rule = dict(test, RightOperand=pattern)
        assert field_predicate(rule, fields, {field: domain}) == (
            "{{ assigned.answer }} in " + repr(sorted(expected))
        )
        assert field_predicate(rule, fields, {}) is None
        assert field_predicate(rule, fields, {field: {"LRGC"}}) is None


@pytest.mark.parametrize("pattern", ["(X+)+", "L|H", "L.*G.*", "[A-Z]", "^", "X" * 129, "lr"])
def test_ambiguous_case_or_unsupported_pattern_requires_review(pattern):
    rule = dict(Operator="MatchesRegex", RightOperand=pattern)
    assert matching_field_values(rule, {"LRGC", "LRBC"}) is None
