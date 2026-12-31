"""A page and its trailing assignments use the same realized block order."""

from uuid import uuid4

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from edsl.surveys.question_plan import block_positions
from tests.surveys.test_qsf_balanced_allocation import run
from tests.surveys.test_qsf_group_conditions import group
from tests.surveys.test_qsf_native_randomization import instrument, randomizer
from tests.surveys.test_qsf_stratified_allocation import branch


def write(code):
    return dict(Type="EmbeddedData", FlowID="write_" + code,
                EmbeddedData=[dict(Field="last_service", Type="Custom", Value=code)])


def nested(balanced=True):
    data = instrument([["bus"], ["rail"], ["bike"], ["car"], ["finish"]])
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    arms = [
        randomizer([group(name, page, write(name)) for name, page in zip(names, pages)], label)
        for names, pages, label in [
            (["bus", "rail"], flow[:2], "public"), (["bike", "car"], flow[2:4], "private"),
        ]
    ]
    flow[:] = [randomizer(arms, SubSet=1, EvenPresentation=balanced), flow[-1]]
    data["SurveyElements"][4]["Payload"]["QuestionText"] = "Finally, rate ${e://Field/last_service}"
    return data


@pytest.mark.parametrize("balanced", [True, False])
def test_nested_draw_pipes_the_last_page_of_the_chosen_arm(tmp_path, balanced):
    result = import_qsf(nested(balanced), allocation_scope="pages_" + uuid4().hex)
    assert not result.diagnostics
    package = tmp_path / "pages.ep"
    result.survey.git.save(str(package), sync_coop=False)
    saved = Survey.git.load(str(package), sync_coop=False)
    plans = [a for a in result.assignments if a.get("kind") == "shuffled_page_writes"]
    assert len(plans) == 2
    field = plans[-1]["fields"]["last_service"]
    assert field in saved["finish"].question_text
    for row in run(saved, [str(i) for i in range(8)]):
        shown = [n for n in row["randomization"]["exposure_order"] if n in {"bus", "rail", "bike", "car"}]
        assert set(shown) in ({"bus", "rail"}, {"bike", "car"})
        assert row.answer[field] == shown[-1]


def conditional():
    data = instrument([["choices"], ["bus"], ["rail"], ["finish"]])
    data["SurveyElements"][0]["Payload"].update(
        QuestionType="MC", Selector="MAVR", ChoiceOrder=["1", "2"],
        Choices={"1": {"Display": "Bus"}, "2": {"Display": "Train"}},
    )
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    arms = [branch("QIDchoices", str(i), [flow[i], write(name)], name)
            for i, name in enumerate(["bus", "rail"], 1)]
    flow[:] = [flow[0], randomizer(arms), flow[-1]]
    return data


def test_eligible_pages_alone_can_overwrite_the_field():
    result = import_qsf(conditional())
    assert not result.diagnostics
    survey = Survey.from_dict(result.survey.to_dict())
    plan, = [a for a in result.assignments if a.get("kind") == "shuffled_page_writes"]
    orders = set()
    for seed in range(12):
        drawn = survey.draw_question_plan(order_seed=seed)
        pages = [n for n in drawn["order"] if n in ("bus", "rail")]
        orders.add(tuple(pages))
        for choices in ([], ["Bus"], ["Train"], ["Train", "Bus"]):
            context = {"run": {"block_positions": block_positions(drawn["block_order"])}}
            answers = {"choices.answer": choices}
            shown = []
            for name in drawn["order"]:
                index = survey.question_names.index(name)
                if survey.rule_collection.skip_question_before_running(index, answers):
                    continue
                if name in pages:
                    shown.append(name)
                if survey[name].question_type == "compute":
                    context[name] = survey[name].answer_question_directly(context)
                    answers[name + ".answer"] = context[name]["answer"]
            assert shown == [n for n in pages if {"bus": "Bus", "rail": "Train"}[n] in choices]
            assert context[plan["fields"]["last_service"]]["answer"] == (shown[-1] if shown else "")
    assert len(orders) == 2


@pytest.mark.parametrize("fault", ["dynamic", "early_read", "partial", "jump", "duplicate", "unknown"])
def test_ambiguous_assignment_keeps_draw_for_review(fault):
    data = nested()
    child = data["SurveyElements"][-1]["Payload"]["Flow"][0]["Flow"][0]
    group_a, group_b = child["Flow"]
    if fault == "dynamic":
        group_a["Flow"][1]["EmbeddedData"][0]["Value"] = "${e://Field/x}"
    elif fault == "early_read":
        data["SurveyElements"][1]["Payload"]["QuestionText"] = "${e://Field/last_service}"
    elif fault == "partial":
        child["SubSet"] = 0
    elif fault == "jump":
        data["SurveyElements"][0]["Payload"]["SkipLogic"] = [{"Condition": "Selected"}]
    elif fault == "duplicate":
        group_b["FlowID"] = group_a["FlowID"]
    else:
        group_b["Unsupported"] = True
    result = import_qsf(data, allocation_scope="test")
    assert any(d.feature == "Randomizer" for d in result.diagnostics)
    assert not any(a.get("kind") == "shuffled_page_writes" for a in result.assignments)
