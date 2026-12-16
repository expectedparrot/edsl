"""An earlier written choice may not have been seen in a shuffled interview."""

import pytest

from edsl import Model, QuestionFreeText, Survey
from edsl.interop.qsf import import_qsf
from edsl.surveys.dag.execution import execution_dependencies
from edsl.surveys.exceptions import SurveyError
from edsl.surveys.ordered_route import OrderedRoute
from tests.surveys.test_qsf_native_randomization import instrument, shuffle


def example():
    return Survey([QuestionFreeText(question_name=n, question_text=n) for n in ("source", "note", "end")])


GUARD = "{{ source.answer if source else None }} != 'yes'"
BLOCKS = {"A": ["source"], "B": ["note"]}


@pytest.mark.parametrize("expr, names", [
    ("True", ["source"]),
    ("{{ source.answer }} == 'yes'", ["source"]),
    (GUARD + " or {{ source.answer }} == 'yes'", ["source"]),
    (GUARD, ["unknown"]),
    ("{{ note.answer if note else None }} == 'no'", ["note"]),
    (GUARD, "source"),
])
def test_require_guarded_named_prior_read(expr, names):
    with pytest.raises(SurveyError):
        example().add_skip_rule("note", expr, prior_answers=names)


def test_no_implicit_opt_in_or_weakening_other_dependencies():
    with pytest.raises(SurveyError):
        example().add_skip_rule("note", GUARD).randomize_block_order("draw", BLOCKS)
    survey = example().add_skip_rule("note", GUARD, prior_answers=("source",))
    survey.add_skip_rule("note", "{{ source.answer }} == 'maybe'")
    with pytest.raises(SurveyError):
        survey.randomize_block_order("draw", BLOCKS)


@pytest.mark.parametrize("order, visible", [("AB", True), ("BA", False)])
def test_local_runner_uses_realized_order(order, visible):
    survey = example().add_skip_rule("note", GUARD, prior_answers=("source",))
    survey.randomize_block_order("draw", BLOCKS, allowed_orders=[list(order)])
    survey = Survey.from_dict(survey.to_dict())
    assert not execution_dependencies(survey, written_order=False).get("note")
    result = survey.by(Model("test", canned_response="yes")).run(
        cache=False, disable_remote_inference=True, disable_remote_cache=True, progress_bar=False,
    )[0]
    assert ("note" in result["randomization"]["exposure_order"]) == visible
    assert result.answer["end"] == "yes"


def qsf():
    data = instrument([["earlier"], ["local", "followup"], ["last"]])
    elems = data["SurveyElements"]
    for e in elems[:2]:
        e["Payload"].update(QuestionType="MC", Selector="SAVR", ChoiceOrder=["1", "2"],
                            Choices={"1": {"Display": "Yes"}, "2": {"Display": "No"}})
    group = {"Type": "If"}
    for i, source in enumerate(("QIDearlier", "QIDlocal")):
        group[str(i)] = dict(
            Type="Expression", LogicType="Question", QuestionID=source,
            ChoiceLocator=f"q://{source}/SelectableChoice/1", Operator="Selected",
            **({"Conjunction": "Or"} if i else {}),
        )
    elems[2]["Payload"]["DisplayLogic"] = {"0": group, "Type": "BooleanExpression"}
    shuffle(data)
    return data


@pytest.mark.parametrize("local", ["Yes", "No"])
@pytest.mark.parametrize("key", ["earlier", "earlier.answer"])
def test_import_preserves_current_block_terms_and_ignores_later_saved_values(local, key):
    report = import_qsf(qsf())
    survey = Survey.from_dict(report.survey.to_dict())
    assert survey.question_order["block_order"]
    rule, = survey.rule_collection.non_default_rules
    assert rule.prior_answers == ("earlier",)
    answers = {key: "Yes", "local": local}
    forward = OrderedRoute(survey)
    reverse = OrderedRoute(survey, ["local", "followup", "earlier", "last"])
    assert forward.next("local", answers) == "followup"
    assert reverse.next("local", answers) == ("followup" if local == "Yes" else "earlier")
    assert forward.next("local", {"local": local}) == ("followup" if local == "Yes" else "last")
    assert answers[key] == "Yes"


def test_no_guess_for_negative_predicate():
    data = qsf()
    data["SurveyElements"][2]["Payload"]["DisplayLogic"]["0"]["0"]["Operator"] = "NotSelected"
    report = import_qsf(data)
    assert any(d.feature == "Randomizer" for d in report.diagnostics)
    assert not any(r.prior_answers for r in report.survey.rule_collection)


def test_mixed_predicate_on_one_source_stays_open():
    data = qsf()
    group = data["SurveyElements"][2]["Payload"]["DisplayLogic"]["0"]
    group["2"] = dict(group["0"], Operator="NotSelected", Conjunction="Or")
    report = import_qsf(data)
    assert any(d.feature == "Randomizer" for d in report.diagnostics)
