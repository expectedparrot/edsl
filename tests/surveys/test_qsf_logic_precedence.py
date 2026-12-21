"""Qualtrics evaluates AND before OR, keeping each logic set intact."""

from itertools import product

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from edsl.interop.qsf.logic import boolean_expression
from edsl.surveys.in_page_conditions import is_visible
from tests.surveys.test_qsf_native_randomization import instrument
from tests.surveys.test_qsf_stratified_allocation import branch, exposure_route


def group(kind, first, *rest):
    def term(name):
        return branch("QID" + name, "1", [], "FL")["BranchLogic"]["0"]["0"]

    result = {"Type": kind, "0": term(first)}
    for index, (join, name) in enumerate(rest, 1):
        key = "Conjuction" if index % 2 else "Conjunction"
        result[str(index)] = {**term(name), key: join}
    return result


def logic():
    return {
        "Type": "BooleanExpression",
        "0": group("If", "a", ("Or", "b"), ("And", "c")),
        "1": group("AndIf", "d"),
        "2": group("ElseIf", "e"),
        "3": group("AndIf", "f"),
    }


@pytest.mark.parametrize("mode", ["display", "branch", "live"])
def test_mixed_logic_preserves_both_levels_after_reload(mode):
    names = list("abcdef")
    data = instrument([names + ["follow"], ["finish"]] if mode == "live"
                      else [names, ["follow"], ["finish"]])
    elements = data["SurveyElements"]
    for item in elements[:6]:
        item["Payload"].update(
            QuestionType="MC", Selector="SAVR",
            Choices={"1": {"Display": "Yes"}, "2": {"Display": "No"}},
            ChoiceOrder=["1", "2"],
        )
    if mode == "branch":
        flow = elements[-1]["Payload"]["Flow"]
        flow[1] = dict(branch("QIDa", "1", [flow[1]], "FL_test"), BranchLogic=logic())
    elif mode == "live":
        elements[6]["Payload"]["InPageDisplayLogic"] = dict(logic(), inPage=True)
    else:
        elements[6]["Payload"]["DisplayLogic"] = logic()
    report = import_qsf(data)
    assert not any(d.feature in ("BranchLogic", "DisplayLogic") for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    for flags in product([True, False], repeat=len(names)):
        a, b, c, d, e, f = flags
        expected = ((a or (b and c)) and d) or (e and f)
        answers = {name: "Yes" if flag else "No" for name, flag in zip(names, flags)}
        assert ("follow" in exposure_route(survey, answers)) is expected
        if mode == "live":
            assert is_visible(report.in_page_conditions["follow"], answers) is expected


@pytest.mark.parametrize("bad", ["unknown", "missing", "conflict", "unmapped"])
def test_mixed_logic_does_not_drop_unsupported_conditions(bad):
    data = logic()
    item = data["0"]["1"]
    if bad == "unknown":
        item["Conjuction"] = "Xor"
    elif bad == "missing":
        del item["Conjuction"]
    elif bad == "conflict":
        item["Conjunction"] = "And"
    else:
        del item["QuestionID"]
    assert boolean_expression(data, lambda term: term.get("QuestionID")) is None
