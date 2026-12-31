"""Recover a row policy only inside the same repeated experimental design."""

from copy import deepcopy
import json

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import randomizer
from tests.surveys.test_qsf_peer_orders import shuffled_source, source
from tests.test_cli_qsf import invoke


def repeated(shuffle):
    data = shuffled_source(False) if shuffle else source(True)
    elements = data["SurveyElements"]
    root = elements[-1]["Payload"]
    root["Flow"] = [randomizer(root["Flow"])]
    return data


@pytest.mark.parametrize("shuffle", [True, False])
def test_fixed_and_shuffled_are_separate_from_block_order(shuffle, tmp_path):
    data = repeated(shuffle)
    original = deepcopy(data)
    key = data["SurveyElements"][0]["PrimaryAttribute"]
    report = import_qsf(data)
    info = report.inferred_matrix_orders[key]
    assert info["flow_id"] == "FL_order"
    assert info["witnesses"] == report.order_evidence[key]["witnesses"]
    assert len(info["controls"]) == (5 if shuffle else 11)
    assert info["randomization"] == {"Type": "All" if shuffle else "None"}
    assert report.choice_layouts[key]["randomization"] is None
    assert not report.proposed_choice_layouts
    assert any(d.feature == "InferredMatrixOrder" and d.source_id == key for d in report.diagnostics)
    assert not any(d.feature == "Randomization" and d.source_id == key for d in report.diagnostics)
    saved = Survey.from_dict(report.survey.to_dict())
    name, = next(q["edsl_names"] for q in report.questions if q["qid"] == key)
    assert saved[name].randomize_items == shuffle
    plans = [saved.draw_question_plan(order_seed=i, sampling_seed=i) for i in range(16)]
    assert len({tuple(p["order"]) for p in plans}) > 1
    for kind in ("All", "None"):
        layout = {key: dict(choice_ids=info["choice_ids"], randomization={"Type": kind})}
        restored = import_qsf(data, choice_layouts=layout)
        assert not restored.inferred_matrix_orders
        assert restored.survey[name].randomize_items == (kind == "All")
    assert data == original

    path = tmp_path / "experiment.qsf"
    path.write_text(json.dumps(data))
    result, receipt = invoke(path, tmp_path / "draft.json")
    assert result.exit_code == 0, result.output
    assert receipt["data"]["inferred_matrix_orders"] == report.inferred_matrix_orders
    assert any(w["code"] == "QSF_INFERRED_MATRIX_ORDER" for w in receipt["warnings"])
    out = tmp_path / "strict.ep"
    result, _ = invoke(path, out, "--strict")
    assert result.exit_code and not out.exists()


@pytest.mark.parametrize("shuffle", [True, False])
@pytest.mark.parametrize("change", [
    "different_draw", "other_position", "reused_block", "different_page", "hidden",
    "reversal", "balanced", "fixed_peer", "missing_control", "script", "changed_validation",
    "extra_order", "partial_layout", "answer_order",
])
def test_ambiguous_pools_still_need_review(change, shuffle):
    data = repeated(shuffle)
    elements = data["SurveyElements"]
    target, other = [e["Payload"] for e in elements[:2]]
    blocks = elements[-2]["Payload"]
    root = elements[-1]["Payload"]["Flow"]
    draw, = root
    if change == "different_draw":
        draw["SubSet"] -= 1
        root.append(draw["Flow"].pop())
    if change == "other_position":
        blocks[0]["BlockElements"].reverse()
    if change == "reused_block":
        root.append(dict(draw["Flow"][0], FlowID="FL_again"))
    if change == "different_page":
        blocks[0]["BlockElements"].insert(1, {"Type": "Page Break"})
    if change == "hidden":
        target["Randomization"]["Advanced"] = {"Undisplayed": ["1"]}
    if change == "reversal":
        target["Randomization"]["ConsistentScaleReversal"] = True
    if change == "balanced":
        target["Randomization"]["EvenPresentation"] = True
    if change == "fixed_peer":
        other["Randomization"]["Type"] = "None" if shuffle else "All"
    if change == "missing_control":
        del other["Randomization"]
    if change == "script":
        other["QuestionJS"] = "custom()"
    if change == "changed_validation":
        target["Validation"] = {"Settings": {"ForceResponse": "ON"}}
    if change == "extra_order":
        target["Randomization"]["TotalRandSubset"] = "1"
    if change == "partial_layout":
        other["Randomization"] = {"Type": "Advanced", "Advanced": None}
    if change == "answer_order":
        target["AnswerOrder"].reverse()
    assert not import_qsf(data).inferred_matrix_orders


def test_one_known_copy_needs_more_than_one_other_bank_per_block():
    data = repeated(True)
    elements = data["SurveyElements"]
    elements[2]["Payload"]["Randomization"] = {"Type": "Advanced"}
    assert len(import_qsf(data).proposed_choice_layouts) == 2
    for i, block in enumerate(elements[-2]["Payload"]):
        item = deepcopy(elements[2 * i + 1])
        q = item["Payload"]
        key = item["PrimaryAttribute"] = q["QuestionID"] = f"QIDextra{i}"
        q["DataExportTag"] = f"extra{i}"
        q["Choices"]["1"]["Display"] = "North"
        elements.insert(-2, item)
        block["BlockElements"].append({"Type": "Question", "QuestionID": key})
    report = import_qsf(data)
    assert set(report.inferred_matrix_orders) == {"QIDg0_0", "QIDg1_0"}
    for info in report.inferred_matrix_orders.values():
        assert info["witnesses"] == ["QIDg2_0"]
        assert not set(info["controls"]).intersection(report.inferred_matrix_orders)


def priority_grids():
    from tests.surveys.test_qsf_native_randomization import instrument
    from tests.surveys.test_qsf_peer_orders import checkbox_grids

    data = instrument([["first"], ["second"], ["third"], ["fixed"]])
    data["SurveyElements"][:-2] = checkbox_grids()["SurveyElements"][:-2]
    for element in data["SurveyElements"][:-2]:
        raw = element["Payload"]
        key = raw["QuestionID"]
        expr = dict(Type="Expression", LogicType="Question", QuestionID=key,
                    ChoiceLocator=f"q://{key}/SelectedAnswerCount/1",
                    Operator="LessThanOrEqual", RightOperand="2")
        logic = {"Type": "BooleanExpression", "0": {"Type": "If", "0": expr}}
        raw["Validation"] = {"Settings": {
            "Type": "CustomValidation", "ForceResponse": "OFF", "CustomValidation": {"Logic": logic},
        }}
    return data


def test_consecutive_priority_grids_keep_the_local_write_in(tmp_path):
    data = priority_grids()
    original = deepcopy(data)
    report = import_qsf(data)
    info = report.inferred_matrix_orders["QIDfirst"]
    assert info["kind"] == "pinned_write_in"
    assert info["witnesses"] == ["QIDsecond", "QIDthird"] and info["controls"] == ["QIDfixed"]
    assert info["column_limits"] == {"Important": 2}
    assert info["randomization"]["Advanced"]["FixedOrder"] == ["{~Randomized~}"] * 3 + ["8"]
    assert info["randomization"]["Advanced"]["RandomizeAll"] == ["2", "5", "6"]
    assert report.choice_layouts["QIDfirst"]["randomization"] is None
    assert not report.proposed_choice_layouts
    assert report.survey["first"].items_to_pin == ["Other"]
    assert not report.survey["fixed"].randomize_items
    assert report.survey["first"].column_limits == info["column_limits"]
    assert report.humanize_schema["questions"]["first"]["row_text_questions"] == {"Other": "first_text_8"}
    assert data == original

    path = tmp_path / "priority.qsf"
    path.write_text(json.dumps(data))
    target = tmp_path / "draft.ep"
    result, receipt = invoke(path, target)
    assert result.exit_code == 0, result.output
    assert receipt["data"]["inferred_matrix_orders"] == report.inferred_matrix_orders
    assert any(w["code"] == "QSF_INFERRED_MATRIX_ORDER" for w in receipt["warnings"])
    saved = Survey.git.load(target, sync_coop=False)
    assert saved["first"].randomize_items and saved["first"].items_to_pin == ["Other"]
    strict = tmp_path / "strict.ep"
    result, _ = invoke(path, strict, "--strict")
    assert result.exit_code and not strict.exists()
    for policy in (info["randomization"], {"Type": "None"}):
        confirmed = import_qsf(data, choice_layouts={
            "QIDfirst": dict(choice_ids=info["choice_ids"], randomization=policy),
        })
        assert not confirmed.inferred_matrix_orders
        assert confirmed.survey["first"].randomize_items == (policy["Type"] == "Advanced")


@pytest.mark.parametrize("change", [
    "uncapped", "limit", "control_cap", "reused", "interleaved", "separate", "pool", "no_control",
    "configuration", "balance", "wrong_question", "nested", "second_gap", "reversal", "block_order", "mixed",
])
def test_pinned_draft_requires_the_same_task_in_one_run(change):
    data = priority_grids()
    first, second, third, control, blocks, root = [e["Payload"] for e in data["SurveyElements"]]
    flow = root["Flow"]
    if change == "uncapped":
        first.pop("Validation")
    elif change in ("limit", "control_cap", "wrong_question"):
        raw = control if change == "control_cap" else third
        expr = raw["Validation"]["Settings"]["CustomValidation"]["Logic"]["0"]["0"]
        if change == "wrong_question":
            expr["ChoiceLocator"] = "q://QIDsecond/SelectedAnswerCount/1"
        else:
            expr["RightOperand"] = "1"
    elif change == "reused":
        flow.append(dict(flow[1], FlowID="FL_again"))
    elif change == "interleaved":
        flow.insert(1, flow.pop())
    elif change == "separate":
        flow.insert(1, {"Type": "EmbeddedData", "FlowID": "FL_gap", "EmbeddedData": []})
    elif change == "pool":
        second["Randomization"]["Advanced"]["Undisplayed"] = ["5"]
    elif change == "no_control":
        flow.pop()
    elif change == "configuration":
        first["Configuration"] = {"MobileFirst": True}
    elif change == "balance":
        first["Randomization"]["EvenPresentation"] = True
    elif change == "nested":
        flow[2] = randomizer([flow[2]])
    elif change == "second_gap":
        third["Randomization"]["Advanced"] = None
    elif change == "reversal":
        first["Randomization"]["ConsistentScaleReversal"] = True
    elif change == "block_order":
        blocks[1]["Options"] = {"RandomizeQuestions": "All"}
    elif change == "mixed":
        extra = deepcopy(data["SurveyElements"][1])
        extra["PrimaryAttribute"] = "QIDextra"
        extra["Payload"].update(QuestionID="QIDextra", DataExportTag="extra", Randomization={"Type": "All"},
                                Answers={"1": {"Display": "Different"}})
        data["SurveyElements"].insert(0, extra)
        blocks[2]["BlockElements"].append({"Type": "Question", "QuestionID": "QIDextra"})
    assert not import_qsf(data).inferred_matrix_orders
