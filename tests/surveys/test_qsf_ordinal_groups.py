"""The saved block order supplies position-specific prompts."""

from copy import deepcopy
import json
from itertools import permutations

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from edsl.surveys.question_plan import block_positions
from tests.surveys.test_qsf_counter_pages import expression
from tests.surveys.test_qsf_native_randomization import instrument, randomizer
from tests.test_cli_qsf import invoke


def write(fid, key, value):
    return dict(Type="EmbeddedData", FlowID=fid, EmbeddedData=[
        dict(Type="Custom", Field=key, VariableType="String", Value=value)
    ])


def study():
    data = instrument([("alpha",), ("beta",), ("gamma",)])
    *items, _, flow = data["SurveyElements"]
    init = write("start", "number", "1")
    init["EmbeddedData"] += write("default", "header", "One")["EmbeddedData"]
    groups = []
    for item, block in zip(items, flow["Payload"]["Flow"]):
        item["Payload"].update(QuestionType="DB", Selector="TB", QuestionText="Stage ${e://Field/header}")
        fid = block["FlowID"]
        after = [write(fid + "_add", "number", "$e{1+e://Field/number}")]
        for i, header in enumerate(["Two", "Three", "Done"], 2):
            cond = expression(LogicType="EmbeddedField", LeftOperand="number", Operator="EqualTo", RightOperand=str(i))
            after.append(dict(Type="Branch", FlowID=fid + "_if" + str(i), BranchLogic=cond,
                              Flow=[write(fid + "_set" + str(i), "header", header)]))
        groups.append(dict(Type="Group", FlowID=fid + "_group", Flow=[
            block, dict(Type="Group", FlowID=fid + "_end", Flow=after)
        ]))
    draw = randomizer(groups, EvenPresentation=True)
    flow["Payload"]["Flow"] = [init, draw]
    return data, draw


def test_all_task_orders_after_round_trip():
    data, _ = study()
    previous = deepcopy(data)
    report = import_qsf(data)
    assert data == previous
    assignments = {p["block"]: p for p in report.assignments if p["kind"] == "ordinal_fields"}
    assert len(assignments) == 3
    survey = Survey.from_dict(report.survey.to_dict())
    draw, = survey.question_order["block_order"]
    blocks = {b["name"]: b["questions"] for b in survey.question_order["blocks"]}
    assert not draw.get("sample_size")
    for order in permutations(draw["blocks"]):
        run = {"block_positions": block_positions({draw["name"]: order})}
        for label, expected in zip(order, ["One", "Two", "Three"]):
            field, name = blocks[label]
            assert field == assignments[label]["fields"]["header"]
            answer = survey[field].render({"run": run}).question_text
            assert answer == expected
            assert survey[name].render({field: {"answer": answer}}).question_text == "Stage " + expected
    final, = [p for p in report.assignments if p["kind"] == "ordinal_result"]
    assert survey[final["fields"]["header"]].render({}).question_text == "Done"


@pytest.mark.parametrize("change", ["partial", "different", "gap", "increment", "other", "repeat", "unknown"])
def test_require_complete_equal_schedules(change):
    data, draw = study()
    group = draw["Flow"][1]
    steps = group["Flow"][-1]["Flow"]
    case = steps[1]
    if change == "partial":
        draw["SubSet"] = 2
    elif change == "different":
        case["Flow"][0]["EmbeddedData"][0]["Value"] = "Other"
    elif change == "gap":
        steps.pop()
    elif change == "increment":
        steps[0]["EmbeddedData"][0]["Value"] = "$e{2+e://Field/number}"
    elif change == "other":
        case["BranchLogic"]["0"]["0"]["LeftOperand"] = "unknown"
    elif change == "repeat":
        group["Flow"][0]["FlowID"] = "FL_0"
    else:
        case["BranchLogic"]["0"]["0"]["Negate"] = True
    result = import_qsf(data)
    assert not any(p["kind"] == "ordinal_fields" for p in result.assignments)
    assert any(d.feature == "Randomizer" for d in result.diagnostics)


def nested():
    from tests.surveys.test_qsf_counter_pages import source

    data, draw = study()
    trial_data, _ = source()
    *items, blocks, flow = trial_data["SurveyElements"]
    data["SurveyElements"][:0] = items
    bank = data["SurveyElements"][-2]["Payload"]
    for block in blocks["Payload"]:
        bank.append(dict(block, ID=block["ID"] + "_trial"))
    bank.append(dict(ID="BL_pause", BlockElements=[dict(Type="Question", QuestionID="QID99")]))
    data["SurveyElements"].insert(0, dict(Element="SQ", PrimaryAttribute="QID99", Payload=dict(
        QuestionID="QID99", QuestionType="MC", Selector="SAVR", QuestionText="Finished ${e://Field/trial}",
        Choices=[], ChoiceOrder=[], Validation={"Settings": {"ForceResponse": "OFF"}},
    )))
    init = data["SurveyElements"][-1]["Payload"]["Flow"][0]
    init["EmbeddedData"] += write("initial", "trial", "0")["EmbeddedData"]
    arms = []
    for suffix in ("a", "b"):
        def rename(node):
            node["FlowID"] += suffix
            if node.get("ID"):
                node["ID"] += "_trial"
            for child in node.get("Flow", []):
                rename(child)

        group = deepcopy(flow["Payload"]["Flow"][0])
        group["Flow"][0]["EmbeddedData"] += write("i", "trial", "$e{1+e://Field/trial}")["EmbeddedData"]
        save = write("save", "count_" + suffix, "${e://Field/step}")
        save["EmbeddedData"] += write("p", "position_" + suffix, "${e://Field/trial}")["EmbeddedData"]
        cond = expression(LogicType="EmbeddedField", LeftOperand="trial", Operator="LessThan", RightOperand="2")
        group["Flow"][-1]["Flow"].extend([
            dict(Type="Group", FlowID="record", Flow=[save]),
            dict(Type="Branch", FlowID="break", BranchLogic=cond,
                 Flow=[dict(Type="Block", FlowID="pause", ID="BL_pause")]),
        ])
        rename(group)
        group["Flow"][-1]["Flow"][-1]["Flow"][0]["ID"] = "BL_pause"
        arms.append(group)
    draw["Flow"][0]["Flow"].insert(1, randomizer(arms, "inner"))
    return data, arms


def test_nested_positions_use_their_own_draw_and_counter():
    data, _ = nested()
    report = import_qsf(data)
    plans = [p for p in report.assignments if p["kind"] == "trial_position"]
    assert len(plans) == 2
    assert not any(d.feature in ("Randomizer", "BranchLogic") for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    assert len(survey.question_order["block_order"]) == 2
    for seed in range(8):
        run = {"block_positions": block_positions(survey.draw_question_plan(order_seed=seed)["block_order"])}
        for plan in plans:
            pos = run["block_positions"][plan["order"]][plan["block"]]
            key = plan["position"]
            assert survey[key].render({"run": run}).question_text == str(pos)
            assert key in plan["export_answers"].values()
            assert survey[plan["message"]].render({key: {"answer": pos}}).question_text == f"Finished {pos}"


def test_nested_cli_reports_both_orders(tmp_path):
    data, _ = nested()
    path = tmp_path / "trial.qsf"
    path.write_text(json.dumps(data))
    _, body = invoke(path, tmp_path / "trial.ep")
    records = body["data"]["ordinal_groups"]
    assert len({p["order"] for p in records}) == 2
    assert sum(p["kind"] == "trial_position" for p in records) == 2
    assert sum(p["kind"] == "ordinal_fields" for p in records) == 3


def test_changed_break_gate_keeps_the_nested_draw_under_review():
    data, arms = nested()
    arms[1]["Flow"][-1]["Flow"][-1]["BranchLogic"]["0"]["0"]["RightOperand"] = "3"
    report = import_qsf(data)
    assert not any(p["kind"] == "trial_position" for p in report.assignments)
    assert any(d.feature == "Randomizer" for d in report.diagnostics)
