"""A missing matrix policy needs separate evidence from the block permutation."""

from copy import deepcopy
import json

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument, randomizer
from tests.test_cli_qsf import invoke


def battery():
    doc = instrument([["intro_a", "a1", "a2", "a3"], ["intro_b", "b1", "b2", "b3"], ["intro_c", "pairs"]])
    elements = doc["SurveyElements"]
    root = elements[-1]["Payload"]
    root["Flow"] = [randomizer(root["Flow"])]
    blocks = elements[-2]["Payload"]
    for block in blocks[:2]:
        intro, *keys = [e["QuestionID"] for e in block["BlockElements"]]
        layout = dict(FixedOrder=[intro] + ["{~Randomized~}"] * 3,
                      RandomizeAll={"0": keys[0], "4": keys[2], "2": keys[1]}, QuestionsPerPage=0)
        block["Options"] = dict(RandomizeQuestions="Advanced", Randomization={"Advanced": layout})
    for e in elements[:-2]:
        q = e["Payload"]
        if q["DataExportTag"].startswith("intro"):
            q.update(QuestionType="DB", Selector="TB")
        elif q["DataExportTag"] == "pairs":
            q.update(QuestionType="Matrix", Selector="Bipolar",
                     ChoiceOrder=["6", "1", "8"], AnswerOrder=["1", "2"],
                     Choices={"6": {"Display": "Big:Small"}, "1": {"Display": "Wet:Dry"},
                              "8": {"Display": "Light:Dark"}},
                     Answers={"1": {"Display": "1"}, "2": {"Display": "2"}},
                     Randomization=dict(Type="Advanced", Advanced=None, ConsistentScaleReversal=True))
        else:
            q.update(QuestionType="MC", Selector="SAHR", SubSelector="TX", ChoiceOrder=[1, 2, 3],
                     Choices={str(i): {"Display": str(i)} for i in range(1, 4)})
    return doc


def test_scale_draw_is_reviewable_and_can_be_replaced(tmp_path):
    doc = battery()
    original = deepcopy(doc)
    report = import_qsf(doc)
    key = "QIDpairs"
    info = report.inferred_scale_shuffles[key]
    assert info["item_pools"] == {"BL_0": ["QIDa1", "QIDa2", "QIDa3"], "BL_1": ["QIDb1", "QIDb2", "QIDb3"]}
    assert info["flow_id"] == "FL_order" and info["block_id"] == "BL_2"
    assert info["randomization"] == {"Type": "All", "ConsistentScaleReversal": True}
    assert report.choice_layouts[key] == {"choice_ids": ["6", "1", "8"], "randomization": None}
    assert any(d.feature == "InferredScaleShuffle" and d.source_id == key for d in report.diagnostics)
    saved = Survey.from_dict(report.survey.to_dict())
    assert saved["pairs"].randomize_items
    assert saved["pairs"].question_items == ["Big:Small", "Wet:Dry", "Light:Dark"]
    assert saved["pairs"].question_options == ["1", "2"]
    assert len({saved.draw_question_plan(order_seed=i)["order"].index("pairs") for i in range(20)}) == 3
    layout = {key: dict(choice_ids=info["choice_ids"], randomization=dict(info["randomization"], Type="None"))}
    replaced = import_qsf(doc, choice_layouts=layout)
    assert not replaced.inferred_scale_shuffles and not replaced.survey["pairs"].randomize_items
    assert doc == original
    path = tmp_path / "scales.qsf"
    path.write_text(json.dumps(doc))
    result, receipt = invoke(path, tmp_path / "draft.json")
    assert result.exit_code == 0, result.output
    assert receipt["data"]["inferred_scale_shuffles"] == report.inferred_scale_shuffles
    assert any(w["code"] == "QSF_INFERRED_SCALE_SHUFFLE" for w in receipt["warnings"])
    target = tmp_path / "strict.ep"
    result, _ = invoke(path, target, "--strict")
    assert result.exit_code and not target.exists()


@pytest.mark.parametrize("change", [
    "subset", "fixed", "missing", "reverse", "script", "one_scale", "take_two", "hidden",
    "loop", "paged", "fixed_item", "balanced", "duplicate", "shared", "choice_shuffle",
])
def test_reject_weak_or_contradictory_scale_evidence(change):
    doc = battery()
    elements = doc["SurveyElements"]
    draw = elements[-1]["Payload"]["Flow"][0]
    blocks = elements[-2]["Payload"]
    setting = blocks[0]["Options"]["Randomization"]
    layout = setting["Advanced"]
    q = elements[1]["Payload"]
    if change == "subset":
        layout["RandomSubSet"] = ["QIDa3"]
    elif change == "fixed":
        blocks[0]["Options"] = {}
    elif change == "missing":
        del layout["RandomizeAll"]["4"]
    elif change == "reverse":
        q["Randomization"] = {"Type": "ScaleReversal"}
    elif change == "script":
        q["QuestionJS"] = "custom()"
    elif change == "one_scale":
        draw["Flow"].pop(0)
        draw["SubSet"] = 2
    elif change == "take_two":
        draw["SubSet"] = 2
    elif change == "hidden":
        q["DataVisibility"] = {"Hidden": True}
    elif change == "loop":
        blocks[0]["Options"]["Looping"] = "Static"
    elif change == "paged":
        layout["QuestionsPerPage"] = 1
    elif change == "fixed_item":
        layout["FixedOrder"][-1] = "QIDa3"
    elif change == "balanced":
        setting["EvenPresentation"] = True
    elif change == "duplicate":
        blocks[1]["BlockElements"].append(blocks[0]["BlockElements"][1])
    elif change == "shared":
        q["Randomization"] = {"Type": "None", "ConsistentScaleReversal": True}
    elif change == "choice_shuffle":
        q["Randomization"] = {"Type": "All"}
    assert not import_qsf(doc).inferred_scale_shuffles
