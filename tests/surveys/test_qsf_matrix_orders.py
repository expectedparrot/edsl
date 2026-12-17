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
