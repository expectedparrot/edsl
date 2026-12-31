"""Filter nested QSF draws using two earlier numerical answers."""

import json
from itertools import product

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument, randomizer
from tests.surveys.test_qsf_nested_permutations import path
from tests.surveys.test_qsf_stratified_allocation import branch


def design(count=1, balanced=False):
    data = instrument([[x] for x in ("1", "2", "a", "b", "c", "d", "end")])
    elements = data["SurveyElements"]
    for e, name in zip(elements[:2], ("bid", "price")):
        e["Payload"].update(
            DataExportTag=name,
            Validation={"Settings": {"Type": "ContentType", "ContentType": "ValidNumber"}},
        )
    flow = elements[-1]["Payload"]["Flow"]
    arms = []
    for i, op in enumerate(["GreaterThan", "NotEqualTo"]):
        inner = randomizer(flow[2+i*2:4+i*2], f"FL_inner_{i}")
        gate = branch("QID1", 1, [inner], f"FL_gate_{i}")
        locator = "q://QID1/ChoiceTextEntryValue"
        gate["BranchLogic"]["0"]["0"].update(
            Operator=op, ChoiceLocator=locator, LeftOperand=locator,
            QuestionIDFromLocator="QID1", RightOperand="${q://QID2/ChoiceTextEntryValue}",
        )
        arms.append(gate)
    draw = randomizer(arms, SubSet=count, EvenPresentation=balanced)
    flow[:] = [randomizer(flow[:2], "FL_prices"), draw, flow[-1]]
    return data, draw


@pytest.mark.parametrize("balanced", [False, True])
def test_full_shuffle_tests_prior_submissions_at_each_branch(balanced):
    data, _ = design(2, balanced)
    report = import_qsf(data)
    assert not any(d.feature in ("Randomizer", "BranchLogic") for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    assert {a["flow_id"] for a in report.assignments if a["kind"] == "block_order"} == {
        "FL_prices", "FL_order", "FL_inner_0", "FL_inner_1"
    }
    observed = set()
    for seed in range(24):
        for bid, price, expected in [(4, 3, "abcd"), (2, 3, "cd"), (2, 2, ""), (None, 2, "")]:
            seen = path(survey, seed, {"bid": bid, "price": price})
            assert set(seen[:2]) == {"bid", "price"} and seen[-1] == "end"
            assert sorted(seen[2:-1]) == list(expected)
            if expected == "abcd":
                assert set(seen[2:4]) in (set("ab"), set("cd"))
                observed.add(seen[2])
    assert observed == set("abcd")


def test_eligible_pick_one_persists_selection_and_keeps_inner_order(tmp_path):
    from tests.test_cli_qsf import invoke

    data, _ = design()
    source = tmp_path / "draw.qsf"
    source.write_text(json.dumps(data))
    result, receipt = invoke(source, tmp_path / "draw.ep")
    assert result.exit_code == 0, result.output
    assert receipt["data"]["randomization_guides"][0].endswith("/numeric-draws.md")
    plan, = receipt["data"]["uniform_eligible_subsets"]
    assert plan["flow_id"] == "FL_order" and plan["sample_size"] == 1
    survey = Survey.git.load(tmp_path / "draw.ep", sync_coop=False)
    pool, gate = plan["pool"], plan["question"]
    draw, = plan["draws"]
    flags = survey.question_names[survey.question_names.index(pool)-2:survey.question_names.index(pool)]
    views = set()
    for seed, (bid, expected), value in product(
        range(12), [(10, ["0", "1"]), (0, ["1"]), (2, []), (None, [])], [0.0, 0.999]
    ):
        answers = {"bid": bid, "price": 2}
        visible = path(survey, seed, answers)
        for flag in flags:
            if flag in visible:
                answers[flag] = "eligible"
        context = {k: {"answer": v} for k, v in answers.items()}
        answers[pool] = survey[pool].answer_question_directly(context)["answer"]
        assert answers[pool] == expected
        if expected:
            answers[draw] = value
            answers[gate] = survey[gate].answer_question_directly({
                pool: {"answer": expected}, draw: {"answer": value}
            })["answer"]
            selected = expected[0 if value == 0 else -1]
            assert answers[gate] == f"|{selected}|"
        seen = path(survey, seed, answers)
        assert seen == path(survey, seed, answers)
        assert seen[-1] == "end" and (draw in seen) == (gate in seen) == bool(expected)
        shown = tuple(name for name in seen if name in ("a", "b", "c", "d"))
        if expected:
            assert set(shown) == set("ab" if selected == "0" else "cd")
            views.add(shown)
        else:
            assert shown == ()
    assert len(views) == 4


@pytest.mark.parametrize("count", [1, 2])
@pytest.mark.parametrize("change", ["later", "sibling", "repeated", "text", "wrong_id", "unknown"])
def test_draw_never_promotes_an_unproven_comparison(count, change):
    data, draw = design(count)
    elements = data["SurveyElements"]
    flow = elements[-1]["Payload"]["Flow"]
    if change == "later":
        flow[:2] = flow[1::-1]
    elif change == "sibling":
        draw["Flow"].append(flow[0]["Flow"].pop())
        if count == 2:
            draw["SubSet"] = 3
    elif change == "repeated":
        flow.append(dict(flow[0]["Flow"][1], FlowID="FL_again"))
    elif change == "text":
        elements[1]["Payload"].pop("Validation")
    elif change == "wrong_id":
        draw["Flow"][1]["BranchLogic"]["0"]["0"]["QuestionIDFromLocator"] = "QID2"
    else:
        draw["Flow"][0]["Flow"][0]["Flow"][0]["Autofill"] = ["unknown"]
    report = import_qsf(data)
    assert any(d.feature == "Randomizer" for d in report.diagnostics)
    assert not any(a.get("flow_id") == "FL_order" for a in report.assignments)
